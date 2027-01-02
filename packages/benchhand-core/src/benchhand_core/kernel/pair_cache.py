# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The interference of a build, reused per pair from the result cache (result cache design §2 ``pair/1``, §4
Pairs, §5; slice 5, bead bhn-apggz).

Each scene pair of the ``interference`` request has a key document (``store/result-key`` ``PairKeyDocument``)
projected from the request the build would send (:func:`pair_documents`): each occurrence's path, part number,
placement and the sha256 of the STEP the request sends for its part, the joints on its path to the world frame
without their ranges (:func:`chains`), the pair's press fits as the request sends them, the digest of each features
entry they name, the assembling kernel's provider with its environment key and launch digest, and the core's
version. A pair is reused only from a verified entry of exactly that key (:func:`reused_rows`), and the kernel is
asked only the other pairs: the merged rows are then judged together by the checks, with the current record, so a
reused pair is judged as a fresh one would be and only marked, by ``source`` and ``reused_from``.

Nothing here writes into the job directory or judges a pair: the build does
(:func:`benchhand_core.kernel.build_job`), and stores only the rows of a reply whose coverage is ``pass``
(:func:`~benchhand_core.kernel.result_cache.store_pairs`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResultReusedFrom
from benchhand_contracts.models.project.assembly_schema import ProjectJoint
from benchhand_contracts.models.provider.protocol_schema import Pair as ReplyPair
from benchhand_contracts.models.store.result_cache_entry_schema import PairCacheEntry, ResultCachePairPayload
from benchhand_contracts.models.store.result_key_schema import PairKeyDocument
from pydantic import ValidationError

from benchhand_core.kernel.part_key import typed
from benchhand_core.kernel.result_cache import (
    RESULT_CACHE_DIR,
    Hit,
    ResultCache,
    Stored,
    evict,
    lookup_pair,
)
from benchhand_core.kernel.reuse import EVICT_FAILED, STORE_CONFLICT, STORE_FAILED
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record.finding import warning
from benchhand_core.storage.lock import StorageBusyError

__all__ = [
    "PAIR_SCHEMA",
    "Looked",
    "PairKeys",
    "chains",
    "evicted_results",
    "pair_documents",
    "reused_rows",
    "store_findings",
]

PAIR_SCHEMA = "benchhand.pair-key/1"


@dataclass(frozen=True)
class PairKeys:
    """What a build's interference reuses and stores pairs with: the project's result cache, the assembling
    kernel's ``provider`` and the ``runtime_key`` every document names, and each pair's key document, by the pair as
    the request asks it."""

    cache: ResultCache
    provider: str
    runtime_key: str
    documents: Mapping[tuple[str, str], PairKeyDocument]


@dataclass
class Looked:
    """What the lookups found: each reused pair's row, as the kernel gave it to the build that stored it, the build
    that did, and its receipt row (``store/receipt`` ``ReceiptReusedResult``), each by the pair as asked, in the
    order asked; and the finding of each damaged entry, which is a miss."""

    rows: dict[tuple[str, str], ReplyPair] = field(default_factory=dict)
    origins: dict[tuple[str, str], CheckResultReusedFrom] = field(default_factory=dict)
    receipt: list[dict[str, Any]] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _covers(child: str, path: str) -> bool:
    return path == child or path.startswith(f"{child}/")


def _covering(joints: Mapping[str, ProjectJoint], path: str) -> str | None:
    """The joint whose child is ``path`` or its nearest ancestor, as the kernel's kinematics finds it."""
    found = [(len(each.child), ident) for ident, each in joints.items() if _covers(each.child, path)]
    return max(found)[1] if found else None


def _chain(joints: Mapping[str, ProjectJoint], path: str) -> list[dict[str, Any]] | None:
    """The joints on ``path``'s way to the world frame, nearest the world first, each without its range; None when
    they loop."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    ident = _covering(joints, path)
    while ident is not None:
        if ident in seen:
            return None
        seen.add(ident)
        joint = joints[ident]
        found.append(
            {
                "joint": ident,
                "type": joint.type.value,
                "parent": joint.parent,
                "child": joint.child,
                "axis": list(joint.axis),
                "origin": list(joint.origin),
                "nominal": joint.nominal,
            }
        )
        ident = _covering(joints, joint.parent)
    return found[::-1]


def chains(joints: Mapping[str, ProjectJoint], paths: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """The chain of each of ``paths`` (:func:`_chain`), by path; a path whose joints loop has none, so no pair of it
    is keyed."""
    found: dict[str, list[dict[str, Any]]] = {}
    for path in paths:
        chain = _chain(joints, path)
        if chain is not None:
            found[path] = chain
    return found


def _side(
    path: str, placed: Mapping[str, Mapping[str, Any]], steps: Mapping[str, str], chain: Sequence[Any]
) -> dict[str, Any] | None:
    occurrence = placed.get(path)
    if occurrence is None or occurrence["pn"] not in steps:
        return None
    return {
        "occurrence": path,
        "pn": occurrence["pn"],
        "placement": list(occurrence["placement"]),
        "step_sha256": steps[occurrence["pn"]],
        "chain": list(chain),
    }


def pair_documents(
    request: Mapping[str, Any],
    joint_chains: Mapping[str, Sequence[Mapping[str, Any]]],
    entries: Mapping[str, Any],
    provider: Mapping[str, str],
    version: str,
) -> dict[tuple[str, str], PairKeyDocument]:
    """The key document of each pair ``request``, the ``interference`` request as JSON, names, by the pair as it
    names it: projected from the request, with ``joint_chains``, each occurrence's chain (:func:`chains`),
    ``entries``, the features entry of each part the request's features file holds, by part number, ``provider``,
    the assembling kernel's provider with its ``name``, ``runtime_key`` and ``launch``, and ``version``, the core's.
    A pair with no document, such as one whose occurrence has no chain, is never reused or stored."""
    placed = {each["occurrence"]: each for each in request["occurrences"]}
    steps = {each["pn"]: each["step"]["sha256"] for each in request["geometry"]}
    found: dict[tuple[str, str], PairKeyDocument] = {}
    for pair in request.get("pairs") or []:
        one, other = pair["a"], pair["b"]
        first, second = sorted((one, other))
        first_side = _side(first, placed, steps, joint_chains[first]) if first in joint_chains else None
        second_side = _side(second, placed, steps, joint_chains[second]) if second in joint_chains else None
        if first_side is None or second_side is None:
            continue
        fits = list(pair.get("fits") or [])
        named = {first_side["pn"], second_side["pn"]} if fits else set()
        try:
            features = {pn: canonical_sha256(typed(entries[pn])) for pn in sorted(named) if pn in entries}
            found[(one, other)] = PairKeyDocument.model_validate(
                {
                    "schema": PAIR_SCHEMA,
                    "kind": "pair",
                    "a": first_side,
                    "b": second_side,
                    "fits": fits,
                    "features": features,
                    "provider": dict(provider),
                    "benchhand_version": version,
                }
            )
        except (ValidationError, ValueError):
            continue
    return found


def reused_rows(keys: PairKeys, asked: Sequence[tuple[str, str]]) -> Looked:
    """The row of each pair of ``asked`` that a verified entry of exactly its key holds, in the order asked; a
    miss, a damaged entry among them, leaves the pair to the kernel."""
    looked = Looked()
    for pair in asked:
        document = keys.documents.get(pair)
        if document is None:
            continue
        found = lookup_pair(keys.cache, document)
        if not isinstance(found, Hit):
            if found.finding is not None:
                looked.findings.append(found.finding)
            continue
        row = _row_of(found)
        if row is None or not isinstance(found.entry, PairCacheEntry):
            continue
        produced = found.entry.produced
        origin = CheckResultReusedFrom(
            version=produced.version, version_commit=produced.version_commit, job=produced.job
        )
        looked.rows[pair] = row
        looked.origins[pair] = origin
        looked.receipt.append(
            {
                "kind": "pair",
                "key": found.entry.key,
                "key_document": document.model_dump(mode="json", by_alias=True, exclude_none=True),
                "entry": f"{RESULT_CACHE_DIR}/pair/{found.entry.key}",
                "payload_sha256": found.entry.payload_sha256,
                "reused_from": origin.model_dump(mode="json", by_alias=True, exclude_none=True),
            }
        )
    return looked


def _row_of(hit: Hit) -> ReplyPair | None:
    """The kernel's row of the pair ``hit`` holds, as the reply's contract reads it; None when it reads as none."""
    payload = hit.payload
    if not isinstance(payload, ResultCachePairPayload):
        return None
    try:
        return ReplyPair.model_validate(
            payload.pair.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
    except ValidationError:
        return None


def store_findings(stored: Sequence[Stored]) -> list[Finding]:
    """``cache.store_conflict`` (warning) for each pair whose entry, stored first by another build, holds another
    row, so it was marked not reusable, the kernel's answer being unstable; one ``cache.store_failed`` (warning) when
    some pair couldn't be stored, so a later build asks the kernel for it again."""
    found = [
        warning(
            STORE_CONFLICT,
            f"{RESULT_CACHE_DIR}/pair/{each.key}",
            f"the result-cache entry pair/{each.key} holds another row than this build's kernel gave for its pair, "
            "so it is kept, marked not reusable, and the pair runs again in every later build",
        )
        for each in stored
        if each.outcome == "conflict"
    ]
    failed = sum(1 for each in stored if each.outcome == "failed")
    if failed:
        message = (
            f"{failed} interference pairs couldn't be stored in the result cache, such as when the store lock "
            "wasn't free in time, so a later build asks the kernel for them again"
        )
        found.append(warning(STORE_FAILED, f"{RESULT_CACHE_DIR}/pair", message))
    return found


def evicted_results(cache: ResultCache) -> Finding | None:
    """Evict the result cache past its bounds (:func:`~benchhand_core.kernel.result_cache.evict`):
    ``cache.evict_failed`` (warning) when the eviction fails or leaves a folder it couldn't remove whole, so the
    cache holds more until a later eviction; the build goes on."""
    try:
        failed = evict(cache).failed
    except (OSError, StorageBusyError) as failure:
        message = (
            f"the result cache couldn't be evicted ({type(failure).__name__}), so it holds more than its bounds "
            "until the next eviction"
        )
        return warning(EVICT_FAILED, RESULT_CACHE_DIR, message)
    if failed:
        message = (
            f"the result cache's eviction couldn't remove {', '.join(failed)[:600]} whole, so the cache holds those "
            "bytes until a later eviction removes them"
        )
        return warning(EVICT_FAILED, RESULT_CACHE_DIR, message)
    return None
