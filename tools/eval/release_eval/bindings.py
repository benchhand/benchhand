# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The authored case bindings and their drift report (spec 017 FR-008 to FR-014, FR-034).

A binding is the hand-written part of a case: its kind, surface, test and expectation, or the item it duplicates,
or the capability that leaves it not built. ``tools/eval/case-inventory.schema.json`` defines its shape; this
module loads the bindings, checks the rules the schema can't express, and compares them with the source items."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .sources import GAP_SKILLS, InventoryError, SourceItem

BINDINGS_DIR = "tools/eval/inventory/bindings"
CAPABILITIES_FILE = "docs/architecture/capabilities.yaml"
TOOL_SURFACES = frozenset({"mcp", "cli", "debug", "ui"})
"""A tool, an MCP resource or prompt, a CLI command or the UI: the surfaces FR-011 names."""
INSTALLED_KINDS = frozenset({"simple", "journey", "agent"})
"""The kinds FR-011 accepts for a user story or scenario with a tool surface."""
STORY_KINDS = frozenset({"user-story", "acceptance-scenario"})
SHOWN_DRIFT = 20

Binding = dict[str, Any]


class BindingError(InventoryError):
    """A bindings file breaks the format or a binding rule."""


@dataclass
class BindingReport:
    """The drift of FR-009 and the counts the lead reviews: no test yet, or no reviewer yet."""

    unbound: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    awaiting_review: int = 0
    no_test: Counter[str] = field(default_factory=Counter)

    @property
    def drifted(self) -> bool:
        return bool(self.unbound or self.orphans or self.changed)

    def lines(self) -> list[str]:
        lines = [
            f"bindings: {len(self.unbound)} unbound items, {len(self.orphans)} orphan bindings, "
            f"{len(self.changed)} changed digests",
            *_listed("unbound", self.unbound),
            *_listed("orphan", self.orphans),
            *_listed("changed", self.changed),
            f"bindings: {self.awaiting_review} bindings with expected await review (FR-046)",
        ]
        if self.no_test:
            per_file = ", ".join(f"{name} {count}" for name, count in sorted(self.no_test.items()))
            lines.append(f"bindings: {sum(self.no_test.values())} running cases have no test yet: {per_file}")
        return lines


def _listed(label: str, ids: list[str]) -> list[str]:
    more = [f"  {label}: and {len(ids) - SHOWN_DRIFT} more"] if len(ids) > SHOWN_DRIFT else []
    return [f"  {label}: {id_}" for id_ in ids[:SHOWN_DRIFT]] + more


def check_bindings(root: Path, items: list[SourceItem], schema: dict[str, Any]) -> BindingReport:
    """Load every bindings file under `root`, refuse a broken binding, and report the drift against `items`."""
    bindings = load_bindings(root, schema)
    by_id = {item["id"]: item for item in items}
    capabilities = capability_ids(root)
    problems = [
        problem
        for binding in bindings.values()
        for problem in binding_problems(binding, by_id.get(binding["id"]), by_id, capabilities)
    ]
    problems += [
        f"{item['id']}: report_only is only for {', '.join(GAP_SKILLS)}" for item in items if _bad_gap(item)
    ]
    if problems:
        raise BindingError("; ".join(problems))
    return drift(items, bindings)


def _bad_gap(item: SourceItem) -> bool:
    return item["report_only"] and item["id"] not in {f"P-{skill}" for skill in GAP_SKILLS}


def load_bindings(root: Path, schema: dict[str, Any]) -> dict[str, Binding]:
    """Every binding under BINDINGS_DIR, by id; a file that breaks the format, or a second binding of one id, is refused."""
    validator = Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/bindings_file"})
    bindings: dict[str, Binding] = {}
    directory = root / BINDINGS_DIR
    for path in sorted(directory.glob("*.yaml")) if directory.is_dir() else []:
        name = path.relative_to(root).as_posix()
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        _refuse_oracles(name, data)
        errors = sorted(validator.iter_errors(data), key=lambda error: list(error.absolute_path))
        if errors:
            where = "/".join(str(part) for part in errors[0].absolute_path)
            raise BindingError(
                f"{name} breaks the binding format at {where or 'the top'}: {errors[0].message}"
            )
        for binding in data:
            if binding["id"] in bindings:
                raise BindingError(f"{name}: {binding['id']} is bound twice")
            bindings[binding["id"]] = binding | {"file": name}
    return bindings


def _refuse_oracles(name: str, data: Any) -> None:
    for binding in data if isinstance(data, list) else []:
        if isinstance(binding, dict) and "oracles" in binding:
            raise BindingError(
                f"{name}: {binding.get('id')} lists oracles; FR-034's table applies every oracle of its kind, "
                "and a binding can't choose them"
            )


def capability_ids(root: Path) -> frozenset[str]:
    path = root / CAPABILITIES_FILE
    if not path.is_file():
        raise BindingError(f"{CAPABILITIES_FILE} is missing")
    catalogue = yaml.safe_load(path.read_text(encoding="utf-8"))
    return frozenset(capability["id"] for capability in catalogue["capabilities"])


def binding_problems(
    binding: Binding, item: SourceItem | None, items: dict[str, SourceItem], capabilities: frozenset[str]
) -> list[str]:
    """The rules beyond the schema: FR-007 gap items, FR-011 surfaces, FR-012 duplicates, FR-014 capabilities."""
    id_ = binding["id"]
    if item is None:
        return []
    if item["report_only"]:
        return [f"{id_}: a report-only gap item takes no binding (FR-007)"]
    problems = []
    if item["source"]["kind"] in STORY_KINDS and "kind" in binding:
        problems += _story_problems(binding)
    duplicate = binding.get("duplicate_of")
    if duplicate is not None and (duplicate == id_ or duplicate not in items):
        problems.append(f"{id_}: duplicate_of {duplicate} is not another source item (FR-012)")
    capability = binding.get("not_built")
    if capability is not None and capability not in capabilities:
        problems.append(f"{id_}: not_built {capability} is not a capability of {CAPABILITIES_FILE} (FR-014)")
    return problems


def _story_problems(binding: Binding) -> list[str]:
    id_ = binding["id"]
    surface = binding.get("surface")
    if surface is None:
        return [f"{id_}: a user story or scenario binding names its surface (FR-011)"]
    if surface in TOOL_SURFACES and binding["kind"] not in INSTALLED_KINDS:
        return [
            f"{id_}: a {surface} surface binds to simple, journey or agent, not {binding['kind']} (FR-011)"
        ]
    return []


def drift(items: list[SourceItem], bindings: dict[str, Binding]) -> BindingReport:
    """FR-009's three kinds of drift, with the report-only gap items left out of all three."""
    report = BindingReport()
    known = {item["id"] for item in items}
    for item in items:
        binding = bindings.get(item["id"])
        if item["report_only"]:
            continue
        if binding is None:
            report.unbound.append(item["id"])
        elif binding["bound_sha256"] != item["source"]["text_sha256"]:
            report.changed.append(item["id"])
    report.orphans = sorted(id_ for id_ in bindings if id_ not in known)
    for binding in bindings.values():
        report.awaiting_review += "expected" in binding and "reviewed_by" not in binding
        if binding.get("kind") in INSTALLED_KINDS | {"fuzz"} and "test" not in binding:
            report.no_test[Path(binding["file"]).stem] += 1
    return report
