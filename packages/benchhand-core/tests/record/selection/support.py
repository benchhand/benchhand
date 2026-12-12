# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Builders for the selection rule tests: each test rewrites the lamp-arm record's requirements, materials,
capabilities and selection on disk, as a user's edit would, and reads it back through `read_typed`. Every
material, machine, supplier, number and source is a synthetic TST value invented for these tests."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts.models.record import selection_assessment_schema as assessment
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.rules.context import Context, context
from benchhand_core.record.selection.rules.decisions import Judgement, judge

DESIGN = "design"
FIRST_PART = "LMP-0001"
SECOND_PART = "LMP-0002"


def edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def source(kind: str = "user") -> dict[str, Any]:
    return {"kind": kind, "reference": "TST source", "origin": "the TST user"}


def criterion(prop: str, operator: str, value: Any, units: str | None = None, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {"property": prop, "operator": operator, "value": value, "source": source()}
    if units is not None:
        data["units"] = units
    return data | extra


def known(value: Any) -> dict[str, Any]:
    return {"status": "known", "value": value, "basis": "user_declared", "sources": [source()]}


def quantity(value: float, units: str = "mm") -> dict[str, Any]:
    return {"value": value, "units": units}


def requirement(ident: str, *, priority: str = "must", **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": ident,
        "text": f"TST requirement {ident}",
        "rationale": "TST rationale",
        "source": "TST",
        "priority": priority,
        "verification": {"method": "T", "criteria": "TST check"},
    }
    return data | extra


def material(ident: str, form: str = "printed") -> dict[str, Any]:
    return {
        "id": ident,
        "revision": 1,
        "title": f"TST {ident}",
        "level": "family",
        "family": "TST family",
        "grade": {"status": "not_applicable", "reason": "a TST fixture"},
        "form": form,
        "process_state": {"process": "fdm", "conditioning": "dry"},
        "typical_not_allowable": True,
        "properties": [],
    }


def datasheet() -> dict[str, Any]:
    """A synthetic datasheet source: a datasheet, supplier or test source states a url or an artifact."""
    return {
        "kind": "datasheet",
        "reference": "TST datasheet",
        "url": "https://example.test/tst-datasheet",
        "accessed": "2026-12-11",
    }


def grade_material(
    ident: str, form: str = "printed", properties: list[dict[str, Any]] | None = None, **extra: Any
) -> dict[str, Any]:
    """A grade profile, as a datasheet names it: the only level whose values can pass a requirement."""
    data = material(ident, form) | {"level": "grade", "grade": known(f"TST grade of {ident}")}
    data["properties"] = properties or []
    return data | extra


def prop(
    name: str,
    value: dict[str, Any],
    *,
    basis: str = "supplier_typical",
    temperature: tuple[float, float] | None = (0, 60),
    orientation: str | None = None,
) -> dict[str, Any]:
    """One property value of a profile (a `quantity` or an interval with its units), tested over `temperature`
    (None: a temperature property, which has none)."""
    fact: dict[str, Any] = {
        "status": "known",
        "value": value,
        "basis": basis,
        "sources": [datasheet()],
    }
    if basis == "allowable":
        fact |= {"conditions": "TST conditions", "derivation": "TST derivation"}
    tested: dict[str, Any] = {"status": "not_applicable", "reason": "not a test-temperature property"}
    if temperature is not None:
        tested = known({"lower": temperature[0], "upper": temperature[1], "units": "deg_C"})
    conditions: dict[str, Any] = {
        "test_standard": {"status": "not_applicable", "reason": "a TST fixture"},
        "temperature": tested,
        "conditioning": "dry",
    }
    if orientation is not None:
        conditions["orientation"] = known(orientation)
    return {"name": name, "value": fact, "conditions": conditions}


def with_conditions(found: dict[str, Any], **conditions: Any) -> dict[str, Any]:
    """`found`, a property, with more test conditions, such as `conditioning="conditioned"` or `gauge="A50mm"`."""
    return found | {"conditions": found["conditions"] | conditions}


def approval(material_id: str, **extra: Any) -> dict[str, Any]:
    return {"material": material_id, "status": "approved", "source": source()} | extra


def capability(
    ident: str, process: str, approvals: list[dict[str, Any]], provider: str = "local"
) -> dict[str, Any]:
    return {
        "id": ident,
        "revision": 1,
        "title": f"TST {ident}",
        "process": process,
        "provider": provider,
        "materials": approvals,
        "parameters": {},
        "calibrations": [],
    }


def step(kind: str, capability_id: str | None = None, provider: str | None = None) -> dict[str, Any]:
    named: Any = capability_id or {"status": "unknown", "reason": "TST: no capability"}
    data: dict[str, Any] = {"kind": kind, "capability": named}
    if provider is not None:
        data["provider"] = provider
    return data


def cpart(pn: str, material_id: Any, *steps: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"PN": pn, "material_profile": material_id, "route": list(steps)} | extra


def evaluation(ident: str, outcome: str, crit: dict[str, Any] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {"requirement": ident, "outcome": outcome, "method": "TST coupon test"}
    if crit is not None:
        data |= {"criterion": crit, "source": source()}
    return data


def candidate(ident: str, parts: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": ident,
        "title": f"TST {ident}",
        "architecture": "TST architecture",
        "parts": parts,
        "evaluations": [],
        "pros": ["TST pro"],
        "cons": ["TST con"],
        "tradeoffs": ["TST tradeoff"],
    }
    return data | extra


@dataclass
class Fixture:
    """The documents a test rewrites: requirements, material and capability profiles, and the selection's
    candidates, preferences and extra top-level fields."""

    requirements: list[dict[str, Any]]
    materials: list[dict[str, Any]]
    capabilities: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    preferences: list[dict[str, Any]] = field(default_factory=list)
    selection: dict[str, Any] = field(default_factory=dict)


def _replace(data: dict[str, Any], document: dict[str, Any]) -> None:
    data.clear()
    data.update(document)


def write_record(root: Path, fixture: Fixture) -> None:
    """Replace the lamp-arm record's requirements, material and capability profiles and selection candidates. The
    use case lists every local capability as available equipment, so a test that is not about availability is
    not held back by it; a test that is about it edits `product.yaml` after this."""
    design = root / DESIGN
    local = [c["id"] for c in fixture.capabilities if c.get("provider") == "local"]
    if local:
        edit_yaml(
            design / "product.yaml", lambda data: data["use_case"]["capability"].update(equipment=local)
        )

    def rewrite(data: dict[str, Any]) -> None:
        data["requirements"] = fixture.requirements
        data["preferences"] = fixture.preferences

    edit_yaml(design / "requirements.yaml", rewrite)
    edit_yaml(design / "manufacturing/materials.yaml", lambda data: data.update(profiles=fixture.materials))
    edit_yaml(
        design / "manufacturing/capabilities.yaml", lambda data: data.update(profiles=fixture.capabilities)
    )
    document: dict[str, Any] = {
        "status": "assessed",
        "assessment": {"input_sha256": "0" * 64, "method": "TST", "date": "2026-12-11"},
        "candidates": fixture.candidates,
    }
    edit_yaml(
        design / "manufacturing/selection.yaml", lambda data: _replace(data, document | fixture.selection)
    )


def set_use_case(
    root: Path, *, service_class: str | None = None, temperature: tuple[float, float] | None = None
) -> None:
    """State the use case's service class and operating temperature, as a user's edit of `product.yaml` would."""

    def change(data: dict[str, Any]) -> None:
        use_case = data["use_case"]
        if service_class is not None:
            use_case["service_class"] = known(service_class)
        if temperature is not None:
            use_case["environment"]["temperature"] = known(
                {"lower": temperature[0], "upper": temperature[1], "units": "deg_C"}
            )

    edit_yaml(root / DESIGN / "product.yaml", change)


def set_part(root: Path, pn: str, change: Callable[[dict[str, Any]], None]) -> None:
    edit_yaml(root / DESIGN / f"parts/{pn}/part.yaml", change)


def confirmed(primary: str, **extra: Any) -> dict[str, Any]:
    return {
        "status": "confirmed",
        "assessment": {"input_sha256": "0" * 64, "method": "TST", "date": "2026-12-11", "decision": "DR-001"},
        "recommendation": {
            "status": "final",
            "primary": primary,
            "reasons": ["TST: cheapest"],
            "limits": ["TST: none recorded"],
            "what_would_change": ["TST: nothing recorded"],
        }
        | extra,
    }


def judgement(root: Path, *, ready: bool = True) -> Judgement:
    read = read_typed(root)
    assert read.record is not None, read.findings
    return judge(context(read.record), ready=ready)


def tree_digest(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def read_only_judgement(root: Path) -> Judgement:
    """`judgement(root)`, checking that the record tree is byte-identical after it (FR-006, SC-005)."""
    before = tree_digest(root)
    found = judgement(root)
    assert tree_digest(root) == before, "the selection rules never write the record"
    return found


def rules_context(root: Path) -> Context:
    """The rules' view of the record at `root`, for a rule that reads the record beside the decisions."""
    read = read_typed(root)
    assert read.record is not None, read.findings
    return context(read.record)


def decision(found: Judgement, pn: str) -> assessment.SelectionDecision:
    return next(d for d in found.decisions if d.part == pn)


def entry(found: Judgement, pn: str, ident: str) -> assessment.SelectionCandidate:
    return next(c for c in decision(found, pn).candidates if c.id == ident)


def results(
    candidate_entry: assessment.SelectionCandidate, ident: str
) -> list[assessment.SelectionEvaluation]:
    return [e for e in candidate_entry.evaluations if e.subject.id == ident]
