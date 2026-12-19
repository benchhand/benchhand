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

from collections.abc import Iterator
from typing import Any

from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import FormatError, compose_yaml, parse_yaml
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.yaml_edit import value_of

FIT_LIMITS = "migrate.fit_limits_mm"
BENCH_SUB_BUILD = "migrate.bench_sub_build"
RETAINED_BY_SCALAR = "migrate.retained_by_scalar"
DEPRECATED_STATUS = "migrate.deprecated_status"
# The refusals that leave the file's text as it was, so the dry run still validates the copy and reports what the
# validator finds beside them.
HAND_EDIT_CODES = frozenset({FIT_LIMITS, BENCH_SUB_BUILD, RETAINED_BY_SCALAR, DEPRECATED_STATUS})

_SUB_BUILD_REQUIRED = "'sub_build' is a required property"
BLOCK_STYLES = ("|", ">")


def _parent(pointer: str | None) -> str | None:
    return None if pointer is None else pointer.rpartition("/")[0]


def _explains_schema(refusal: Finding, schema: Finding) -> bool:
    """Whether `schema`, a schema error on the refused file, is the violation that `refusal` names."""
    if schema.code != "record.schema" or schema.pointer is None or refusal.pointer is None:
        return False
    if refusal.code == FIT_LIMITS:  # the schema names the fit that holds the key, not the key
        return schema.pointer == _parent(refusal.pointer) and "additionalProperties" in schema.message
    if refusal.code == BENCH_SUB_BUILD:
        return schema.pointer == refusal.pointer and _SUB_BUILD_REQUIRED in schema.message
    return refusal.code == RETAINED_BY_SCALAR and schema.pointer == refusal.pointer


def _explains_decision(refusal: Finding, found: Finding, path: str) -> bool:
    """A deprecated decision's file is left as written, so every schema error of it is the prototype form that the
    refusal names, and a reference to it is to a decision the copy can't read."""
    if found.code == "record.schema":
        return found.path == path
    return (
        found.code == "decision.reference"
        and refusal.subject is not None
        and found.subject == refusal.subject
    )


def explains(refusal: Finding, path: str, found: Finding) -> bool:
    """Whether `found`, a finding on the migrated copy, is the same violation that the hand-edit `refusal` names
    and fixes, so that the refusal stands for it. `path` is the file of `refusal` in the copy. A finding at the same
    file and place that says something else is another violation."""
    if refusal.code == DEPRECATED_STATUS:
        return _explains_decision(refusal, found, path)
    return found.path == path and _explains_schema(refusal, found)


def _mappings(value: Any) -> Iterator[tuple[int, dict[str, Any]]]:
    """The mappings among a list's entries, with their index; anything else is the schema's to refuse."""
    if isinstance(value, list):
        for index, entry in enumerate(value):
            if isinstance(entry, dict):
                yield index, entry


def _fit_findings(path: str, data: Any) -> Iterator[Finding]:
    for index, interface in _mappings(data.get("interfaces") if isinstance(data, dict) else None):
        limits = interface.get("limits")
        for name, fit in limits.items() if isinstance(limits, dict) else ():
            if isinstance(fit, dict) and "limits_mm" in fit:
                yield error(
                    FIT_LIMITS,
                    path,
                    f"the {name} of interface {interface.get('id', index)} holds limits_mm, a key of the "
                    "test project's patched plugin that record version 3 has no field for",
                    pointer=f"/interfaces/{index}/limits/{name}/limits_mm",
                    subject=str(interface["id"]) if isinstance(interface.get("id"), str) else None,
                    action="Copy the hole and shaft limits and the decision id from limits_mm into this fit's "
                    "note, then delete the limits_mm key; the fit keeps its fit text. Then migrate again.",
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
    'scalar with its id written as a quoted flow scalar inside brackets: retained_by: ["<the id>"]. Copy the id '
    "character for character, without the line break that the block scalar ends with. Then migrate again."
)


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


def retained_by_scalar(path: str, text: str) -> Rewrite:
    """A `place` step whose `retained_by` is one step id, not a list of them, is refused, one finding per step.
    Only a place step carries `retained_by`, so the list form is advice for no other kind. A step id written as a
    block scalar gets advice that keeps its characters, since brackets can't wrap it."""
    block = _block_scalar_steps(text)
    findings = tuple(
        error(
            RETAINED_BY_SCALAR,
            path,
            f"the step {step.get('id', index)} gives retained_by as one step id, and record version 3 reads a "
            "list of step ids or an open fact",
            pointer=f"/operations/{index}/retained_by",
            subject=str(step["id"]) if isinstance(step.get("id"), str) else None,
            action=BLOCK_ADVICE if index in block else BRACKET_ADVICE,
        )
        for index, step in _operations(text)
        if step.get("kind") == "place" and isinstance(step.get("retained_by"), str)
    )
    return Rewrite(text, findings)
