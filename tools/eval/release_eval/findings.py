# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding drafts of a round (spec 017 FR-030, FR-031, FR-036 to FR-038; plan, Filing findings).

The suites write one draft per crash class: each fuzz cell to ``<round>/findings/<class>.<cell>.json`` and the agent
suite to ``<round>/agents/findings/<target>/<class>.json``. This module groups them by class into ``findings.json``,
which ``finding.schema.json`` checks, and merges them with the findings of earlier rounds:

- a class that matches an open earlier finding adds its reproducers there, and is no new class;
- a class that matches a closed earlier finding is a new open finding marked ``reopened``, and counts as a new
  class;
- every earlier finding still open is carried forward with its reproducers, whether or not this round's replay of
  them failed: a passing replay never discards retained evidence;
- an earlier P0, P1 or P2 finding marked closed without its regression test is carried forward too, still closed:
  the closing lacks the evidence FR-039 and FR-043 item 3 ask for, so it keeps blocking the verdict;
- the lead's triage lives in the round's ``triage.json`` (``TRIAGE_FILE``), by class, which the report reads and
  never writes: bead ids, regression tests, final severities and statuses (``TRIAGE_FIELDS``) are never rebuilt
  from the drafts, and an editor saving it while the report runs loses nothing (plan, Filing findings). A triage
  holds only for the evidence it judged: a reproducer or a higher draft severity that arrives after it reopens the
  finding at the higher severity until the triage changes, so a later P1 is never hidden;
- ``findings.json`` is generated, and carries the digest of its own content, so a hand edit of it is refused
  rather than replaced: the edit belongs in ``triage.json``;
- a draft holds the input, or the seed and the case id, and no corpus path until its reviewed fix promotes one."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA = Path(__file__).resolve().parents[1] / "finding.schema.json"
TRIAGE_SCHEMA = Path(__file__).resolve().parents[1] / "triage.schema.json"
FINDINGS_FILE = "findings.json"
TRIAGE_FILE = "triage.json"
_CASE_TARGET = re.compile(r"F[0-9]+(?![0-9])")
SPEC = "specs/017-release-eval-fuzz/spec.md"
ORACLE_REFERENCE = {"file": SPEC, "id": "FR-034"}
"""Where the oracles are defined, which every draft cites until triage adds the spec it breaks."""
NEEDS_REGRESSION_TEST = ("P0", "P1", "P2")
"""The severities whose closing needs its regression test (FR-039, FR-043 items 2 and 3)."""
TRIAGE_FIELDS = ("severity", "source_refs", "status", "bead", "regression_test", "corpus_path")
"""What triage and the lead set in a round's ``triage.json``, over the generated finding."""
GENERATED_ONLY = ("draft_severity", "triaged_against")
"""What a round's report records about its own triage: a finding carried into a later round leaves it behind."""


class FindingsError(ValueError):
    """A draft or the schema can't be read: the round stops rather than drop a finding."""


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FindingsError(f"{path} can't be read: {error}") from error


def read_findings(path: Path) -> dict[str, Any]:
    """A ``findings.json``, checked against ``finding.schema.json``. One that can't be read or doesn't validate
    raises: an earlier round's summary may hold the only record of an open finding, and a round's own may hold the
    only copy of its triage."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise FindingsError(f"{path} can't be read: {error}") from error
    return parse_findings(data, path)


def parse_findings(data: bytes, path: Path) -> dict[str, Any]:
    """``read_findings`` of the bytes ``data`` read from ``path``."""
    try:
        document = json.loads(data)
    except ValueError as error:
        raise FindingsError(f"{path} can't be read: {error}") from error
    errors = sorted(Draft202012Validator(load_json(SCHEMA)).iter_errors(document), key=str)
    if errors:
        raise FindingsError(f"{path} doesn't match {SCHEMA.name}: {errors[0].message}")
    return document


def read_triage(round_dir: Path) -> dict[str, dict[str, Any]]:
    """The round's ``triage.json``, by class, checked against ``triage.schema.json``; empty when there is none. One
    that can't be read or doesn't validate raises: it may hold the only copy of the lead's triage."""
    path = round_dir / TRIAGE_FILE
    if not path.exists():
        return {}
    document = load_json(path)
    errors = sorted(Draft202012Validator(load_json(TRIAGE_SCHEMA)).iter_errors(document), key=str)
    if errors:
        raise FindingsError(f"{path} doesn't match {TRIAGE_SCHEMA.name}: {errors[0].message}")
    return document


def read_earlier_rounds(round_dirs: Iterable[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    """The earlier rounds' summaries, oldest first, and the paths of those that count as unread: a summary that
    can't be read or doesn't validate, one that is missing while its round has finding drafts, and one whose
    round's ``triage.json`` changed after it was written: what it holds is unknown, so it never clears a finding."""
    documents, unread = [], []
    for folder in round_dirs:
        path = folder / FINDINGS_FILE
        if path.exists() or _draft_paths(folder):
            document = _earlier_summary(folder)
            if document is None:
                unread.append(str(path))
            else:
                documents.append(document)
    return documents, unread


def _earlier_summary(folder: Path) -> dict[str, Any] | None:
    """The summary of the earlier round in ``folder`` when it reads and holds its round's current triage."""
    try:
        document = read_findings(folder / FINDINGS_FILE)
        triage = read_triage(folder)
    except FindingsError:
        return None
    for finding in document["findings"]:
        if (finding.get("triaged_against") or {}).get("triage") != triage.get(finding["class"]):
            return None
    return document


def unresolved(finding: Mapping[str, Any]) -> bool:
    """Open, or closed without the regression test its severity needs: a blank one names none."""
    test = finding.get("regression_test")
    return finding["status"] == "open" or (
        finding["severity"] in NEEDS_REGRESSION_TEST and not (isinstance(test, str) and test.strip())
    )


def unreplayable(earlier: Sequence[Mapping[str, Any]]) -> list[str]:
    """The open earlier findings with a reproducer that holds no input, the key absent or null, as a seed-only
    record is written: the corpus replay can't run it, so the round's replay of the open findings is incomplete
    (FR-030, FR-043 item 5)."""
    return [
        digest
        for digest, finding in sorted(latest_by_class(earlier).items())
        if finding["status"] == "open" and any(item.get("input") is None for item in finding["reproducers"])
    ]


def _judged(
    finding: Mapping[str, Any], before: Mapping[str, Any] | None, triage: Mapping[str, Any]
) -> dict[str, Any]:
    """The evidence ``triage`` judged: what the round's earlier ``findings.json``, ``before``, recorded for the
    same triage, else what ``before`` showed when the triage was written, else ``finding`` itself."""
    recorded = (before or {}).get("triaged_against")
    if recorded is not None and recorded["triage"] == triage:
        return dict(recorded)
    shown = before or finding
    severity = shown.get("draft_severity", shown["severity"])
    return {"triage": dict(triage), "draft_severity": severity, "reproducers": len(shown["reproducers"])}


def _triaged(
    finding: Mapping[str, Any], before: Mapping[str, Any] | None, triage: Mapping[str, Any] | None
) -> dict[str, Any]:
    """``finding`` with every reproducer ``before`` held, and the lead's ``triage`` over it. Evidence that arrived
    after the triage, another reproducer or a higher draft severity, reopens the finding at the higher of the two
    severities until the triage changes: the triage judged less than there is."""
    reproducers = _union((before or {}).get("reproducers", []), finding["reproducers"], _reproducer_key)
    merged = {**_generated(finding), "reproducers": reproducers, "draft_severity": finding["severity"]}
    if triage is None:
        return merged
    judged = _judged(finding, before, triage)
    merged |= {key: triage[key] for key in TRIAGE_FIELDS if key in triage}
    if len(reproducers) > judged["reproducers"] or finding["severity"] < judged["draft_severity"]:
        merged |= {"status": "open", "severity": min(merged["severity"], finding["severity"])}
    return merged | {"triaged_against": judged}


def keep_triage(
    findings: Sequence[Mapping[str, Any]],
    previous: Mapping[str, Any] | None,
    triage: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """``findings`` with the reproducers of the round's earlier ``findings.json``, ``previous``, and the lead's
    ``triage`` by class; a class that ``previous`` holds and the drafts no longer give stays, under its triage."""
    triage = triage or {}
    earlier = {finding["class"]: finding for finding in (previous or {}).get("findings", [])}
    kept = []
    for finding in findings:
        kept.append(_triaged(finding, earlier.pop(finding["class"], None), triage.get(finding["class"])))
    for before in earlier.values():
        generated = {**before, "severity": before.get("draft_severity", before["severity"])}
        kept.append(_triaged(generated, before, triage.get(before["class"])))
    return sorted(kept, key=lambda finding: finding["class"])


def _generated(finding: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in finding.items() if key not in GENERATED_ONLY}


def _draft_paths(round_dir: Path) -> list[Path]:
    return [
        *sorted((round_dir / "findings").glob("*.json")),
        *sorted((round_dir / "agents" / "findings").glob("*/*.json")),
    ]


def read_drafts(round_dir: Path) -> list[dict[str, Any]]:
    """Every draft the round's suites wrote, each with the path of its reproducer file under the round folder."""
    paths = _draft_paths(round_dir)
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
    carried = {**_generated(prior), "new_class": False}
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
    for digest in sorted({*by_class, *(key for key, found in prior.items() if unresolved(found))}):
        found = _draft_finding(by_class[digest], tag, round_id) if digest in by_class else None
        before = prior.get(digest)
        if before is not None and before["status"] == "open":
            findings.append(_carry(before, found, round_id))
        elif found is not None:
            findings.append({**found, "reopened": before is not None})
        elif before is not None:
            findings.append({**_generated(before), "new_class": False})
    return findings


def content_digest(document: Mapping[str, Any]) -> str:
    """The digest of a ``findings.json`` document's content, its own ``digest`` left out."""
    content = {key: value for key, value in document.items() if key != "digest"}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode("utf-8")).hexdigest()


def findings_document(
    round_id: str, tag: str, findings: Sequence[Mapping[str, Any]], clean: bool
) -> dict[str, Any]:
    """``findings.json``'s content with its digest, checked against ``finding.schema.json``."""
    document: dict[str, Any] = {"round": round_id, "tag": tag, "clean": clean, "findings": list(findings)}
    document["digest"] = content_digest(document)
    Draft202012Validator(load_json(SCHEMA)).validate(document)
    return document


def open_reproducer_files(earlier: Sequence[Mapping[str, Any]], folder: Path) -> int:
    """Write each open earlier finding's reproducers to ``folder`` as ``<target>/<class>.json``, the layout of the
    corpus, for the round to replay before its budget (FR-030). Each reproducer goes under the target its case id
    names, so a class that cells of two targets reached replays in both. Gives how many files it wrote."""
    written = 0
    for digest, finding in sorted(latest_by_class(earlier).items()):
        if finding["status"] != "open" or not finding.get("target"):
            continue
        by_target: dict[str, list[dict[str, Any]]] = {}
        for item in finding["reproducers"]:
            if item.get("input") is not None:
                by_target.setdefault(case_target(item["case_id"], finding["target"]), []).append(
                    {"case_id": item["case_id"], "input": item["input"], "twin": item.get("twin", False)}
                )
        for target, items in sorted(by_target.items()):
            path = folder / target / f"{digest}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            document = {**{key: finding[key] for key in ("class", "signature", "severity")}, "target": target}
            path.write_text(json.dumps({**document, "reproducers": items}, indent=2, sort_keys=True) + "\n")
            written += 1
    return written


def case_target(case_id: str, default: str) -> str:
    """The target a case id names, such as ``F3`` for ``F3/decision``; ``default`` for one that names none."""
    named = _CASE_TARGET.match(case_id)
    return named[0] if named else default
