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

from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.migrate import sub_builds
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.yaml_edit import LayoutError

FIT_LIMITS = "migrate.fit_limits_mm"
BENCH_SUB_BUILD = "migrate.bench_sub_build"
RETAINED_BY_SCALAR = "migrate.retained_by_scalar"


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


def _converted(path: str, text: str) -> bool:
    """The row `assembly-bench-unit` (`sub_builds.py`) converts the file's bench units, or refuses the file with
    its own findings: either way they, not a hand edit, speak for its bench steps."""
    try:
        rewrite = sub_builds.bench_sub_build(path, text)
    except LayoutError:
        return True
    return rewrite.text != text or bool(rewrite.findings)


def bench_sub_build(path: str, text: str) -> Rewrite:
    """A `bench` step with no `sub_build` that the row `assembly-bench-unit` leaves as it is is refused, one
    finding per step: a file the user has begun to key by hand, or a step that opens no unit."""
    if _converted(path, text):
        return Rewrite(text)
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
