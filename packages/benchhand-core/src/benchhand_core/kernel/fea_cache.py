# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""FEA per load case through the result cache (result cache design §2, §5 and §8, slice 4; bead bhn-cxy7r).

A part's solves are cached per load case, never in its part-cache entry (``benchhand.part-key/2``), so a print-hint,
machine, exporter or ``lib/`` edit that rebuilds the part keeps them, and a load-case edit reruns only that case.

- **Key.** :func:`case_documents` gives each load case's ``benchhand.fea-case-key/1`` document from what the solver
  is sent: the case's whole table from the pinned record, the sha256 of the STEP and the ``features.json`` the build
  verified, the diagonal of the part's bounds, the material's ``mechanical`` table, the solver's runtime key and
  launch digest, the tools' key its probe gave and whether the build draws pictures. A case missing any of them has
  no key, and is solved and stored under none: a solver whose probe gave no tools' key caches nothing.
- **Lookup.** :func:`looked_up` reads each keyed case's entry before any solve (:func:`result_cache.lookup_fea`),
  unless the build is ``fresh``; a miss, a damaged entry included, is solved. A hit is only a converged report of
  its part and case, with its verified picture exactly when the key asks for one (the store's and the lookup's
  rules); any other entry is a miss, never a pass.
- **Marks.** Each result judged from a hit says so (:func:`marked`): ``source: reused`` and ``reused_from``; the
  judge runs again with the current record. The receipt lists each hit (:func:`receipt_rows`), and a reused
  picture's producer is ``result-cache/fea/<key>``.
- **Store.** :func:`store_solved` stores only a report ``converged`` here, with its picture when the key asks for
  one, for a case whose key names the solver's tools and launch the build ran it with; it never raises, and a store
  that fails is ``cache.store_failed`` (warning). :func:`evicted` prunes the cache at the build's end."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultReusedFrom
from benchhand_contracts.models.project.materials_schema import MaterialMechanical
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport, AnalysisStatus
from benchhand_contracts.models.store.result_cache_entry_schema import (
    FeaCaseCacheEntry,
    ResultCacheFeaPayload,
)
from benchhand_contracts.models.store.result_key_schema import FeaCaseKeyDocument
from pydantic import ValidationError

from benchhand_core.checks.expected import load_case_subject
from benchhand_core.kernel.fea_stage import SOLVER, FeaPart
from benchhand_core.kernel.part_cache import PartCache
from benchhand_core.kernel.result_cache import (
    RESULT_CACHE_DIR,
    Hit,
    ResultCache,
    evict,
    lookup_fea,
    result_key,
    store_fea_case,
)
from benchhand_core.record.finding import warning
from benchhand_core.storage.lock import StorageBusyError

__all__ = [
    "FEA_PRODUCER_PREFIX",
    "CaseKey",
    "FeaHits",
    "SolverIdentity",
    "case_documents",
    "evicted",
    "looked_up",
    "marked",
    "producer_of",
    "receipt_rows",
    "result_cache_of",
    "store_solved",
]

type CaseKey = tuple[str, str]
"""A load case by its part number and case id."""

FEA_PRODUCER_PREFIX: Final = "result-cache/fea/"
KEY_SCHEMA: Final = "benchhand.fea-case-key/1"
STORE_FAILED: Final = "cache.store_failed"
STORE_CONFLICT: Final = "cache.store_conflict"
EVICT_FAILED: Final = "cache.evict_failed"
_MESSAGE_MAX: Final = 2000


@dataclass(frozen=True)
class SolverIdentity:
    """What a case's key names of the solver and the core: the solver provider's runtime key, the tools' key its
    probe gave, its launch digest and the core's version; each None when the build can't know it, and then no case
    has a key."""

    runtime_key: str | None
    tools_key: str | None
    launch: str | None
    benchhand_version: str | None


@dataclass
class FeaHits:
    """The result cache's hits of a build's load cases: each case's verified entry, by case, in lookup order, and
    the findings the lookups gave, such as ``cache.entry_damaged``."""

    hits: dict[CaseKey, Hit] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    def reports(self) -> dict[CaseKey, AnalysisReport]:
        """Each hit's converged report, by case."""
        return {
            case: hit.payload.report
            for case, hit in self.hits.items()
            if isinstance(hit.payload, ResultCacheFeaPayload)
        }


def result_cache_of(cache: PartCache) -> ResultCache:
    """The result cache beside ``cache``, the build's part cache, in the same project store."""
    return ResultCache(cache.common_dir, cache.project_id, cache.folder.parent / RESULT_CACHE_DIR)


def producer_of(key: str) -> str:
    """The producer a reused picture's output names: its entry, ``result-cache/fea/<key>``."""
    return f"{FEA_PRODUCER_PREFIX}{key}"


def case_documents(
    parts: Sequence[FeaPart],
    mechanical: Callable[[PartFile], MaterialMechanical | None],
    solver: SolverIdentity,
    images: bool,
) -> dict[CaseKey, FeaCaseKeyDocument]:
    """The key document of each load case of ``parts`` that has one, by case, in the parts' and their cases' order."""
    found: dict[CaseKey, FeaCaseKeyDocument] = {}
    if None in (solver.runtime_key, solver.tools_key, solver.launch, solver.benchhand_version):
        return found
    for part in parts:
        table = mechanical(part.part)
        if part.step is None or part.features is None or part.diagonal_mm is None or table is None:
            continue
        common = {
            "schema": KEY_SCHEMA,
            "kind": "fea",
            "pn": part.pn,
            "step_sha256": hashlib.sha256(part.step).hexdigest(),
            "features_sha256": hashlib.sha256(part.features).hexdigest(),
            "diagonal_mm": float(part.diagonal_mm),
            "mechanical": table.model_dump(mode="json", by_alias=True, exclude_none=True),
            "provider": {"name": SOLVER, "runtime_key": solver.runtime_key, "launch": solver.launch},
            "tools_key": solver.tools_key,
            "images": images,
            "benchhand_version": solver.benchhand_version,
        }
        for case in part.part.load_case or []:
            document = _document(
                {**common, "load_case": case.model_dump(mode="json", by_alias=True, exclude_none=True)}
            )
            if document is not None:
                found[(part.pn, case.id)] = document
    return found


def _document(value: Mapping[str, Any]) -> FeaCaseKeyDocument | None:
    try:
        document = FeaCaseKeyDocument.model_validate(value)
        result_key(document)
    except (ValidationError, ValueError):
        return None
    return document


def looked_up(cache: ResultCache, documents: Mapping[CaseKey, FeaCaseKeyDocument]) -> FeaHits:
    """The verified entry of each case of ``documents`` the cache holds one of. A miss is solved; a lookup never
    raises, and one whose entry doesn't verify is a miss, with its ``cache.entry_damaged``."""
    found = FeaHits()
    for case, document in documents.items():
        hit = lookup_fea(cache, document)
        if isinstance(hit, Hit):
            if _sound(hit, case, document):
                found.hits[case] = hit
        elif hit.finding is not None:
            found.findings.append(hit.finding)
    return found


def _sound(hit: Hit, case: CaseKey, document: FeaCaseKeyDocument) -> bool:
    """Whether ``hit`` is a converged report of ``case`` under ``document``, with a picture exactly when it asks for
    one: the lookup checks each already, and this holds the build to it."""
    if not isinstance(hit.entry, FeaCaseCacheEntry) or not isinstance(hit.payload, ResultCacheFeaPayload):
        return False
    report = hit.payload.report
    return (
        report.status is AnalysisStatus.converged
        and (report.part, report.load_case) == case
        and hit.entry.key_document == document
        and document.images == (hit.image is not None)
    )


def reused_from(hit: Hit) -> CheckResultReusedFrom:
    """The version, commit and job that ran ``hit``'s solve and stored it."""
    produced = hit.entry.produced
    return CheckResultReusedFrom(
        version=produced.version, version_commit=produced.version_commit, job=produced.job
    )


def marked(results: Sequence[CheckResult], hits: Mapping[CaseKey, Hit]) -> list[CheckResult]:
    """``results`` with each judged from a hit's report marked ``source: reused``, naming where it came from."""
    subjects = {load_case_subject(*case): hit for case, hit in hits.items()}
    found = []
    for each in results:
        hit = subjects.get(each.subject)
        if hit is not None:
            each = each.model_copy(update={"source": "reused", "reused_from": reused_from(hit)})
        found.append(each)
    return found


def receipt_rows(hits: Mapping[CaseKey, Hit]) -> list[dict[str, Any]]:
    """The receipt's ``reused_results`` row of each hit, in lookup order."""
    rows = []
    for hit in hits.values():
        entry = hit.entry
        rows.append(
            {
                "kind": "fea",
                "key": entry.key,
                "key_document": entry.key_document.model_dump(mode="json", by_alias=True, exclude_none=True),
                "entry": producer_of(entry.key),
                "payload_sha256": entry.payload_sha256,
                "reused_from": reused_from(hit).model_dump(mode="json", exclude_none=True),
            }
        )
    return rows


def store_solved(
    cache: ResultCache,
    documents: Mapping[CaseKey, FeaCaseKeyDocument],
    solved: tuple[Mapping[CaseKey, AnalysisReport], Mapping[CaseKey, bytes]],
    produced: CheckResultReusedFrom,
) -> list[Finding]:
    """Store each report of ``solved`` a case of ``documents`` converged to, with its picture when its key asks for
    one; any other is stored under no key. The warnings of the stores that failed or found a conflict."""
    reports, images = solved
    findings: list[Finding] = []
    for case, document in documents.items():
        report = reports.get(case)
        if report is None or report.status is not AnalysisStatus.converged:
            continue
        image = images.get(case) if document.images else None
        if document.images and image is None:
            continue  # a picture that wasn't drawn is never stored, so a hit never drops it
        done = store_fea_case(cache, document, report, image, produced)
        subject = load_case_subject(*case)
        if done.outcome == "failed":
            message = (
                f"{subject}'s solve couldn't be stored in the result cache, so the next build solves it again"
            )
            findings.append(
                warning(STORE_FAILED, producer_of(done.key), message[:_MESSAGE_MAX], subject=case[0])
            )
        elif done.outcome == "conflict":
            message = (
                f"{subject}'s result-cache entry holds another solve of the same inputs, so it is marked not "
                "reusable and the next build solves it again"
            )
            findings.append(
                warning(STORE_CONFLICT, producer_of(done.key), message[:_MESSAGE_MAX], subject=case[0])
            )
    return findings


def evicted(cache: ResultCache) -> Finding | None:
    """Prune the result cache (:func:`~benchhand_core.kernel.result_cache.evict`): ``cache.evict_failed`` (warning)
    when it fails or leaves a folder it couldn't remove whole, and the build goes on."""
    try:
        failed = evict(cache).failed
    except (OSError, StorageBusyError) as failure:
        message = f"the result cache couldn't be pruned ({type(failure).__name__}), so it holds more until the next build"
        return warning(EVICT_FAILED, RESULT_CACHE_DIR, message)
    if failed:
        message = f"the result cache's eviction couldn't remove {', '.join(failed)} whole"[:_MESSAGE_MAX]
        return warning(EVICT_FAILED, RESULT_CACHE_DIR, message)
    return None
