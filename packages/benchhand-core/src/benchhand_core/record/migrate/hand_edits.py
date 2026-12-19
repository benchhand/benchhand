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

from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.rules.interfaces import FITS

FIT_LIMITS = "migrate.fit_limits_mm"
BENCH_SUB_BUILD = "migrate.bench_sub_build"
RETAINED_BY_SCALAR = "migrate.retained_by_scalar"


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


def retained_by_scalar(path: str, text: str) -> Rewrite:
    """A step whose `retained_by` is one step id, not a list of them, is refused, one finding per step."""
    findings = tuple(
        error(
            RETAINED_BY_SCALAR,
            path,
            f"the step {step.get('id', index)} gives retained_by as one step id, and record version 3 reads a "
            "list of step ids or an open fact",
            pointer=f"/operations/{index}/retained_by",
            subject=str(step["id"]) if isinstance(step.get("id"), str) else None,
            action=f"Write retained_by as a list: retained_by: [{step['retained_by'][:60]}]. Then migrate again.",
        )
        for index, step in _operations(text)
        if isinstance(step.get("retained_by"), str)
    )
    return Rewrite(text, findings)
