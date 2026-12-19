# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Rules for the forms of the test project's record that no prototype commit has and record version 3 can't
read as written. Migrate is deprecated (spec 003, owner answer 003-Q4), so these rules convert nothing: each
finds the form and refuses its file with one finding per item, at the item's pointer, naming the hand edit
that makes it read (docs/contract/record-migration.md, "Hand edits the dry run asks for"). The text is never
changed, so a rule changes nothing on its own output and a file that holds none of the forms passes through.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

from benchhand_contracts.models.record.assembly_schema import RetainingSteps
from benchhand_contracts.models.record.drawing_schema import Fit1
from pydantic import ValidationError
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import FormatError, compose_yaml, parse_yaml
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.yaml_edit import value_of
from benchhand_core.record.rules.decisions import no_record
from benchhand_core.record.rules.interfaces import FITS

FIT_LIMITS = "migrate.fit_limits_mm"
BENCH_SUB_BUILD = "migrate.bench_sub_build"
RETAINED_BY_SCALAR = "migrate.retained_by_scalar"
DEPRECATED_STATUS = "migrate.deprecated_status"
PLACEMENT_UNCHECKED = "migrate.placement_unchecked"  # the note that the dry run's placement probe was skipped
# The refusals that leave the file's text as it was, so the dry run still validates the copy and reports what the
# validator finds beside them.
HAND_EDIT_CODES = frozenset({FIT_LIMITS, BENCH_SUB_BUILD, RETAINED_BY_SCALAR, DEPRECATED_STATUS})

_SUB_BUILD_REQUIRED = "'sub_build' is a required property"
BLOCK_STYLES = ("|", ">")
# The keys a fit of record version 3 declares, from the generated contract model (both forms of a fit hold the same).
FIT_KEYS = frozenset(field.alias or name for name, field in Fit1.model_fields.items())


def _parent(pointer: str | None) -> str | None:
    return None if pointer is None else pointer.rpartition("/")[0]


def _at(document: Any, pointer: str) -> Any:
    """The value at the JSON pointer `pointer` of `document`, None when it holds none there."""
    value = document
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            return None
    return value


def _only_limits_mm(document: Any, pointer: str) -> bool:
    """Whether the fit at `pointer` of `document` holds no undeclared key but `limits_mm`. The schema error names
    the fit, not its keys, so a fit with another undeclared key keeps that error."""
    fit = _at(document, pointer)
    return isinstance(fit, dict) and set(fit) - FIT_KEYS == {"limits_mm"}


def _explains_schema(refusal: Finding, schema: Finding, document: Any) -> bool:
    """Whether `schema`, a schema error on the refused file, is the violation that `refusal` names."""
    if schema.code != "record.schema" or schema.pointer is None or refusal.pointer is None:
        return False
    if refusal.code == FIT_LIMITS:  # the schema names the fit that holds the key, not the key
        return (
            schema.pointer == _parent(refusal.pointer)
            and "additionalProperties" in schema.message
            and _only_limits_mm(document, schema.pointer)
        )
    if refusal.code == BENCH_SUB_BUILD:
        return schema.pointer == refusal.pointer and _SUB_BUILD_REQUIRED in schema.message
    return refusal.code == RETAINED_BY_SCALAR and schema.pointer == refusal.pointer


def _explains_decision(refusal: Finding, found: Finding, path: str) -> bool:
    """A deprecated decision's file is left as written, so every schema error of it is the prototype form that the
    refusal names, and a reference to its id that finds no readable record is to the decision the copy can't
    read. Any other reference finding, such as a readable decision of the same id that names itself, stays."""
    if found.code == "record.schema":
        return found.path == path
    return (
        found.code == "decision.reference"
        and refusal.subject is not None
        and found.subject == refusal.subject
        and found.message == no_record(refusal.subject)
    )


def explains(refusal: Finding, path: str, found: Finding, document: Any = None) -> bool:
    """Whether `found`, a finding on the migrated copy, is the same violation that the hand-edit `refusal` names
    and fixes, so that the refusal stands for it. `path` is the file of `refusal` in the copy, and `document` its
    parsed data, which a fit refusal needs (None when it doesn't read). A finding at the same file and place that
    says something else is another violation."""
    if refusal.code == DEPRECATED_STATUS:
        return _explains_decision(refusal, found, path)
    return found.path == path and _explains_schema(refusal, found, document)


def _mappings(value: Any) -> Iterator[tuple[int, dict[str, Any]]]:
    """The mappings among a list's entries, with their index; anything else is the schema's to refuse."""
    if isinstance(value, list):
        for index, entry in enumerate(value):
            if isinstance(entry, dict):
                yield index, entry


def _bounds(value: Any) -> str | None:
    """`<low>/<high>` of a [low, high] pair of numbers, else None."""
    numbers = isinstance(value, list) and len(value) == 2
    if not numbers or any(isinstance(n, bool) or not isinstance(n, int | float) for n in value):
        return None
    return f"{value[0]}/{value[1]}"


def _limits_text(limits: Any) -> str | None:
    """`limits_mm hole <low>/<high>, shaft <low>/<high> (<decision>)` of a limits_mm mapping, else None: a key
    other than hole, shaft and decision, a bound that is no pair of numbers, no bound at all, or a decision that is
    no non-empty text."""
    if not isinstance(limits, dict) or not set(limits) <= {"hole", "shaft", "decision"}:
        return None
    bounds = [(side, _bounds(limits[side])) for side in ("hole", "shaft") if side in limits]
    decision = limits.get("decision")
    if not bounds or any(text is None for _, text in bounds):
        return None
    if decision is not None and (not isinstance(decision, str) or not decision):
        return None
    text = "limits_mm " + ", ".join(f"{side} {shown}" for side, shown in bounds)
    return text if decision is None else f"{text} ({decision})"


def limits_note(fit: Mapping[str, Any]) -> str | None:
    """The note of `fit` once the hand edit has moved its limits_mm into it: the fit's own note, `; ` and the
    limits, or the limits alone. None when its limits_mm or its note isn't a form this text can carry. A sealed
    snapshot's fit is read with this note (`migrate.sealed`), so a hand edit that writes it keeps the sealed and
    the current fit the same."""
    text = _limits_text(fit.get("limits_mm"))
    note = fit.get("note")
    if text is None or (note is not None and (not isinstance(note, str) or not note)):
        return None
    return text if note is None else f"{note}; {text}"


def _fit_action(fit: Mapping[str, Any]) -> str:
    note = limits_note(fit)
    if note is None:
        return (
            "Copy the hole and shaft limits and the decision id from limits_mm into this fit's note, then delete "
            "the limits_mm key; the fit keeps its fit text. Then migrate again."
        )
    shown = json.dumps(note, ensure_ascii=False)
    return (
        f"Set this fit's note to {shown}, which holds its limits and decision after any note it had, then "
        "delete the limits_mm key; the fit keeps its fit text. A sealed version that holds this fit reads it "
        "with that note. Then migrate again."
    )


def fits(interface: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """The fits of an interface's `limits` that are mappings, by field name: only the fit fields the contract names
    (press_fit, running_fit, locating_fit). Any other key of `limits` is an extension field, which the record
    holds as it is written, so neither the rule nor a sealed read touches it."""
    limits = interface.get("limits")
    if not isinstance(limits, dict):
        return
    for name in FITS:
        fit = limits.get(name)
        if isinstance(fit, dict):
            yield name, fit


def _fit_findings(path: str, data: Any) -> Iterator[Finding]:
    for index, interface in _mappings(data.get("interfaces") if isinstance(data, dict) else None):
        for name, fit in fits(interface):
            if "limits_mm" in fit:
                yield error(
                    FIT_LIMITS,
                    path,
                    f"the {name} of interface {interface.get('id', index)} holds limits_mm, a key of the "
                    "test project's patched plugin that record version 3 has no field for",
                    pointer=f"/interfaces/{index}/limits/{name}/limits_mm",
                    subject=str(interface["id"]) if isinstance(interface.get("id"), str) else None,
                    action=_fit_action(fit),
                )


def fit_limits(path: str, text: str) -> Rewrite:
    """A fit with `limits_mm` is refused, one finding per fit."""
    return Rewrite(text, tuple(_fit_findings(path, parse_yaml(text))))


def _operations(text: str) -> Iterator[tuple[int, dict[str, Any]]]:
    data = parse_yaml(text)
    return _mappings(data.get("operations") if isinstance(data, dict) else None)


def bench_sub_build(path: str, text: str) -> Rewrite:
    """A `bench` step with no `sub_build` is refused, one finding per step."""
    findings = tuple(
        error(
            BENCH_SUB_BUILD,
            path,
            f"the bench step {step.get('id', index)} names no sub_build, which a bench step requires",
            pointer=f"/operations/{index}",
            subject=str(step["id"]) if isinstance(step.get("id"), str) else None,
            action="Add sub_build: <id> to this step, where <id> is the id of the subassemblies entry that the "
            "unit builds. Give the same sub_build to each later step that works on the unit, and set the part "
            "of the step that installs the finished unit to that id. Then migrate again.",
        )
        for index, step in _operations(text)
        if step.get("kind") == "bench" and "sub_build" not in step
    )
    return Rewrite(text, findings)


BRACKET_ADVICE = (
    "Wrap the existing retained_by value in brackets, unchanged, to make it a list of one step id: "
    "retained_by: [<the value>]. Then migrate again."
)
BLOCK_ADVICE = (
    "The retained_by value is a YAML block scalar (> or |), which brackets can't wrap. Replace the whole block "
    'scalar with a list of one quoted string: retained_by: ["<the decoded string>"]. Keep the decoded string as '
    "it is; write it as a double-quoted flow scalar with YAML escapes if needed (\\n for a line break it holds). "
    "Then migrate again."
)
NOT_A_STEP_ID = (
    " Its decoded value is not a valid step id, so record version 3 refuses it in the list as well: retained_by "
    "lists the ids of the steps that retain the part."
)


def _valid_step_id(value: str) -> bool:
    """Whether `value` is a step id that record version 3's `retained_by` list holds (the generated contract)."""
    try:
        RetainingSteps.model_validate([value])
    except ValidationError:
        return False
    return True


def _block_scalar_steps(text: str) -> frozenset[int]:
    """The indexes of the operations whose `retained_by` is written as a block scalar (`>-`, `|`, ...)."""
    try:
        root = compose_yaml(text).root
    except FormatError:
        return frozenset()
    steps = value_of(root, "operations") if isinstance(root, MappingNode) else None
    if not isinstance(steps, SequenceNode):
        return frozenset()
    found = set()
    for index, step in enumerate(steps.value):
        node = value_of(step, "retained_by") if isinstance(step, MappingNode) else None
        if isinstance(node, ScalarNode) and node.style in BLOCK_STYLES:
            found.add(index)
    return frozenset(found)


def _retained_by_refusal(path: str, index: int, step: dict[str, Any], block: bool) -> Finding:
    """The refusal of the place step at `index`, whose `retained_by` is one step id, written as a block scalar when
    `block`. A block scalar's decoded value that isn't a step id is named as such, and the advice keeps it."""
    message = (
        f"the step {step.get('id', index)} gives retained_by as one step id, and record version 3 reads a list of "
        "step ids or an open fact"
    )
    action = BRACKET_ADVICE
    if block:
        action = BLOCK_ADVICE
        if not _valid_step_id(step["retained_by"]):
            message = f"{message}; its decoded value is not a valid step id"
            action = f"{action}{NOT_A_STEP_ID}"
    return error(
        RETAINED_BY_SCALAR,
        path,
        message,
        pointer=f"/operations/{index}/retained_by",
        subject=str(step["id"]) if isinstance(step.get("id"), str) else None,
        action=action,
    )


def retained_by_scalar(path: str, text: str) -> Rewrite:
    """A `place` step whose `retained_by` is one step id, not a list of them, is refused, one finding per step.
    Only a place step carries `retained_by`, so the list form is advice for no other kind. A step id written as a
    block scalar gets advice that keeps its decoded string, since brackets can't wrap it."""
    block = _block_scalar_steps(text)
    findings = tuple(
        _retained_by_refusal(path, index, step, index in block)
        for index, step in _operations(text)
        if step.get("kind") == "place" and isinstance(step.get("retained_by"), str)
    )
    return Rewrite(text, findings)
