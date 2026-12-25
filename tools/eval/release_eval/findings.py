# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding drafts of a round (spec 017 FR-030, FR-031, FR-036 to FR-038; plan, Filing findings).

The suites write one draft per crash class: the fuzz cells to ``<round>/findings/<class>.json`` and the agent suite
to ``<round>/agents/findings/<target>/<class>.json``. This module groups them by class into ``findings.json``,
which ``finding.schema.json`` checks, and merges them with the findings of earlier rounds:

- a class that matches an open earlier finding adds its reproducers there, and is no new class;
- a class that matches a closed earlier finding is a new open finding marked ``reopened``, and counts as a new
  class;
- every earlier finding still open is carried forward with its reproducers, whether or not this round's replay of
  them failed: a passing replay never discards retained evidence;
- a draft holds the input, or the seed and the case id, and no corpus path until its reviewed fix promotes one."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA = Path(__file__).resolve().parents[1] / "finding.schema.json"
SPEC = "specs/017-release-eval-fuzz/spec.md"
ORACLE_REFERENCE = {"file": SPEC, "id": "FR-034"}
"""Where the oracles are defined, which every draft cites until triage adds the spec it breaks."""


class FindingsError(ValueError):
    """A draft or the schema can't be read: the round stops rather than drop a finding."""


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FindingsError(f"{path} can't be read: {error}") from error


def read_drafts(round_dir: Path) -> list[dict[str, Any]]:
    """Every draft the round's suites wrote, each with the path of its reproducer file under the round folder."""
    paths = [
        *sorted((round_dir / "findings").glob("*.json")),
        *sorted((round_dir / "agents" / "findings").glob("*/*.json")),
    ]
    drafts = []
    for path in paths:
        document = load_json(path)
        document.setdefault("reproducer_file", path.relative_to(round_dir).as_posix())
        drafts.append(document)
    return drafts


def _reproducer_key(reproducer: Mapping[str, Any]) -> str:
    return json.dumps(
        [reproducer["case_id"], reproducer.get("input"), reproducer.get("seed")], sort_keys=True
    )


def _union(first: Iterable[Any], second: Iterable[Any], key: Any = lambda value: value) -> list[Any]:
    """``first`` then what ``second`` adds, each once, in order."""
    seen: dict[Any, Any] = {}
    for value in [*first, *second]:
        seen.setdefault(key(value), value)
    return list(seen.values())


def _draft_finding(drafts: Sequence[Mapping[str, Any]], tag: str, round_id: str) -> dict[str, Any]:
    """The finding of one class from its drafts: the highest severity, every reproducer once."""
    first = drafts[0]
    reproducers: list[Any] = []
    for draft in drafts:
        reproducers = _union(reproducers, draft["reproducers"], _reproducer_key)
    finding: dict[str, Any] = {
        "class": first["class"],
        "signature": first["signature"],
        "oracle": first["signature"]["oracle"],
        "severity": min(draft["severity"] for draft in drafts),
        "source_refs": [ORACLE_REFERENCE],
        "target": first.get("target", ""),
        "cells": _union([], (draft["cell"] for draft in drafts if draft.get("cell"))),
        "detail": _union([], (draft["detail"] for draft in drafts if draft.get("detail"))),
        "reproducers": reproducers,
        "reproducer_files": _union([], (draft["reproducer_file"] for draft in drafts)),
        "candidate": tag,
        "status": "open",
        "reopened": False,
        "new_class": True,
        "found_in": [round_id],
        "bead": None,
        "regression_test": None,
    }
    return finding


def _carry(prior: Mapping[str, Any], found: Mapping[str, Any] | None, round_id: str) -> dict[str, Any]:
    """An open earlier finding, with the reproducers and files this round's drafts of the class add."""
    carried = {**prior, "new_class": False}
    if found is not None:
        carried["reproducers"] = _union(prior["reproducers"], found["reproducers"], _reproducer_key)
        carried["reproducer_files"] = _union(prior["reproducer_files"], found["reproducer_files"])
        carried["severity"] = min(prior["severity"], found["severity"])
        carried["found_in"] = _union(prior.get("found_in", []), [round_id])
    return carried


def latest_by_class(earlier: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """Each class's finding from the latest earlier ``findings.json`` that holds it (oldest document first)."""
    latest: dict[str, Mapping[str, Any]] = {}
    for document in earlier:
        for finding in document["findings"]:
            latest[finding["class"]] = finding
    return latest


def build_findings(
    drafts: Sequence[Mapping[str, Any]], tag: str, round_id: str, earlier: Sequence[Mapping[str, Any]] = ()
) -> list[dict[str, Any]]:
    """The round's findings (FR-030, FR-031): one per crash class, new, reopened or carried forward."""
    by_class: dict[str, list[Mapping[str, Any]]] = {}
    for draft in drafts:
        by_class.setdefault(draft["class"], []).append(draft)
    prior = latest_by_class(earlier)
    findings = []
    for digest in sorted({*by_class, *(key for key, found in prior.items() if found["status"] == "open")}):
        found = _draft_finding(by_class[digest], tag, round_id) if digest in by_class else None
        before = prior.get(digest)
        if before is not None and before["status"] == "open":
            findings.append(_carry(before, found, round_id))
        elif found is not None:
            findings.append({**found, "reopened": before is not None})
    return findings


def findings_document(
    round_id: str, tag: str, findings: Sequence[Mapping[str, Any]], clean: bool
) -> dict[str, Any]:
    """``findings.json``'s content, checked against ``finding.schema.json``."""
    document = {"round": round_id, "tag": tag, "clean": clean, "findings": list(findings)}
    Draft202012Validator(load_json(SCHEMA)).validate(document)
    return document


def open_reproducer_files(earlier: Sequence[Mapping[str, Any]], folder: Path) -> int:
    """Write each open earlier finding's reproducers to ``folder`` as ``<target>/<class>.json``, the layout of the
    corpus, for the round to replay before its budget (FR-030). Gives how many files it wrote."""
    written = 0
    for digest, finding in sorted(latest_by_class(earlier).items()):
        items = [
            {"case_id": item["case_id"], "input": item["input"], "twin": item.get("twin", False)}
            for item in finding["reproducers"]
            if "input" in item
        ]
        if finding["status"] == "open" and finding.get("target") and items:
            path = folder / finding["target"] / f"{digest}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            document = {key: finding[key] for key in ("class", "signature", "target", "severity")}
            path.write_text(json.dumps({**document, "reproducers": items}, indent=2, sort_keys=True) + "\n")
            written += 1
    return written
