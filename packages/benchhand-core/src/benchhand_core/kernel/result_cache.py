# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result cache's store, lookup, conflict marking and eviction (result cache design §2 to §5; slice 3, beads
bhn-amdbz and bhn-8aikd).

The cache holds the raw kernel and solver output of one sweep side, one interference pair or one load case, one
folder per key: ``<C>/result-cache/{sweep,pair,fea}/<key>/entry.json`` (``store/result-cache-entry``), beside
``<C>/part-cache/`` in the project's local store in git's common dir, so every worktree reads the same entries. It
never holds a check result: the checks judge a reused output again with the current record. The folder mechanics
are the part cache's (:mod:`~benchhand_core.kernel.cache_folder`): the root is opened with no link followed, and
every read, rename and removal goes through its descriptor.

- **Keys.** :func:`result_key` is the sha256 of the RFC 8785 bytes of the typed form of the key document
  (``store/result-key``), as :func:`~benchhand_core.kernel.part_key.part_key` computes it, with a sweep side's
  ``near`` left out: that is the lookup name. The entry binds ``near`` itself with ``near_sha256``, the sha256 of its
  typed form in its order, so an edit to a stored ``near`` is damage. A sweep side's entry is reused only when
  ``near_of``, the caller's test of its current static occurrences against the entry's envelope, gives exactly the
  entry's ``near``, compared typed and in order: the same occurrences, each with the same pn, placement and STEP,
  no other, and none twice. A match of the name alone never credits a side.
- **Lookup** (:func:`lookup_sweep`, :func:`lookup_pair`, :func:`lookup_fea`) takes no lock and raises nothing for
  what it finds. ``entry.json`` is read with no link followed, checked by type and size first, at most 1 MiB for a
  sweep or pair entry and 4 MiB for a load case's; it must be strict JSON, at most 64 deep, that the entry schema
  accepts, of the kind asked, whose ``key`` names its folder and whose key document gives that key, whose payload
  hashes to ``payload_sha256`` and is its key document's subject's result, and whose picture, when it has one, is a
  regular file of the entry of its recorded size and sha256 that
  :func:`~benchhand_core.kernel.field_image.read_png` reads as a whole PNG. An entry not
  reusable, or holding a pending conflict record, is a plain miss; a damaged one a miss with
  ``cache.entry_damaged`` (info). Once it verifies, its key must still name the folder read, with the same
  ``entry.json`` and no pending record. A miss is never credit.
- **Store.** Only a passing result is stored. :func:`store_sweep_sides` and :func:`store_pairs` take the kernel's
  whole reply and check its coverage is ``pass``, with no failure and an output its contract accepts, **before** they
  extract any subject or row (bhn-8aikd): a reply that isn't stores nothing, whatever rows it holds. A sweep side is
  stored only as ``pass`` or ``fail``, with its ``moving`` equal to the key document's, its ``engaged`` within its
  ``near`` and an envelope (design §5.6). :func:`store_fea_case` stores only a ``converged`` report, with its picture,
  a PNG :func:`~benchhand_core.kernel.field_image.read_png` reads whole, exactly when the key document asks for one.
  Every store refuses a result that isn't its key document's subject's: a sweep side of another joint or side, a
  pair row of other occurrences, a report of another part or case; a lookup finds such an entry damaged. Each entry
  is written to a temporary folder claimed under the store
  lock, then renamed into place under the lock, never over anything there. A sweep or pair entry skips the fsyncs: a
  torn one fails its checks and is a miss, and a lost one costs a rerun. A store never raises: one that can't write
  reports ``failed`` and leaves nothing reusable under the key; one whose sync fails after it placed its entry
  reports what it did with ``durable`` False.
- **Conflict** [C-41]. A sound entry already at the key with the same whole key document and another payload is kept
  and marked ``reusable: false``, first through a pending record linked to its ``entry.json``, which takes no new
  data, so a store stopped at any later step, by a kill or a full disk, leaves a miss;
  with the same payload it is kept as it is. One with another key document, a sweep side whose ``near`` changed, is
  replaced, as a damaged one is. One already marked not reusable with the same key document is kept.
- **Eviction** (:func:`evict`, :func:`evict_held`, which ``benchhand gc`` runs) keeps the newest :data:`KEEP`
  entries by ``produced.at`` of each (joint, side), pair of occurrences and (pn, case), then the newest under
  :data:`TOTAL_CAP` bytes over the whole cache, and removes the rest and every damaged entry: each first renamed out
  of the key namespace, then removed. It also removes what a crashed store or eviction left. A kind folder that
  lists more than :data:`LISTING_CAP` names is moved out, so its entries miss, and removed a bounded part per
  eviction. Each entry moved out counts as it is renamed, so an eviction a failure stops still reports it.

The pause points ``result-cache.<step>(<subject>)``, with the steps ``reading``, ``verifying``, ``rechecking``,
``rechecked``, ``entry_written``, ``conflict_pending`` and ``renamed``, and ``result-cache.evict_selected``, serve the
fault tests. A subject is ``<joint>/<side>``, ``<a>+<b>`` or ``<pn>/<case>``."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Final, Literal

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.process.check_result_schema import CheckResultReusedFrom
from benchhand_contracts.models.provider.protocol_schema import (
    KernelInterferenceOutput,
    KernelJointSweepOutput,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport, AnalysisStatus
from benchhand_contracts.models.store.result_cache_entry_schema import (
    FeaCaseCacheEntry,
    PairCacheEntry,
    ResultCacheEntry,
    ResultCacheFeaPayload,
    ResultCachePairPayload,
    ResultCacheSweepPayload,
    SweepSideCacheEntry,
)
from benchhand_contracts.models.store.result_key_schema import (
    FeaCaseKeyDocument,
    PairKeyDocument,
    ResultKeyOccurrence,
    SweepSideKeyDocument,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import BaseModel, ValidationError

from benchhand_core import telemetry
from benchhand_core.kernel.cache_folder import (
    ENTRY_FILE,
    EVICT_PREFIX,
    FOLDER_FLAGS,
    STORE_PREFIX,
    Damaged,
    abandoned,
    claim,
    finish_mark,
    mark_unreusable,
    moved_out,
    pending,
    published,
    read_as,
    read_file,
    remove_at,
    remove_bounded,
    still_published,
)
from benchhand_core.kernel.field_image import MAX_IMAGE_BYTES, read_png
from benchhand_core.kernel.part_key import typed
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.middleware.parse import ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.project.faults import fault_point
from benchhand_core.project.pause import pause
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import PASS, HookOutcome
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import sync_fd, write_new_at
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "ENTRY_DAMAGED",
    "IMAGE_FILE",
    "KEEP",
    "KINDS",
    "LISTING_CAP",
    "RESULT_CACHE_DIR",
    "TOTAL_CAP",
    "Evicted",
    "Eviction",
    "Hit",
    "Miss",
    "ResultCache",
    "Stored",
    "evict",
    "evict_held",
    "lookup_fea",
    "lookup_pair",
    "lookup_sweep",
    "receipt_row",
    "result_key",
    "reused_from",
    "store_fea_case",
    "store_pairs",
    "store_sweep_sides",
]

type Kind = Literal["sweep", "pair", "fea"]
type KeyDocument = SweepSideKeyDocument | PairKeyDocument | FeaCaseKeyDocument
type Entry = SweepSideCacheEntry | PairCacheEntry | FeaCaseCacheEntry
type Payload = ResultCacheSweepPayload | ResultCachePairPayload | ResultCacheFeaPayload
type NearOf = Callable[[Sequence[Any]], Sequence[ResultKeyOccurrence] | None]
"""A sweep lookup's test of the scene: given the entry's envelope, each static occurrence whose box, at its current
placement, meets it grown by the margin, in the request's order; None when it can't tell, such as an occurrence with
no bounds, which is a miss."""

RESULT_CACHE_DIR: Final = "result-cache"
KINDS: Final[tuple[Kind, ...]] = ("sweep", "pair", "fea")
IMAGE_FILE: Final = "image.png"
ENTRY_DAMAGED: Final = "cache.entry_damaged"
KEEP: Final = 5
"""The entries eviction keeps of each (joint, side), pair of occurrences and (pn, case), the newest (design §3)."""
TOTAL_CAP: Final = 256 << 20
"""The most bytes the whole result cache keeps, its oldest entries evicted first (design §3)."""
LISTING_CAP: Final = 50_000
"""The most names eviction lists in a kind folder; a larger one is moved out and removed whole (design §3)."""
ENTRY_CAPS: Final[Mapping[Kind, int]] = {"sweep": 1 << 20, "pair": 1 << 20, "fea": 4 << 20}
"""The most bytes of one ``entry.json`` read, by kind (design §3, ADR-0026)."""
ENTRY_DEPTH: Final = 64
ENTRY_FORMAT: Final = "benchhand.result-cache-entry/1"
ENTRY_SCHEMA: Final = contract_id("store/result-cache-entry.schema.json")
_PAYLOADS: Final[Mapping[Kind, type[BaseModel]]] = {
    "sweep": ResultCacheSweepPayload,
    "pair": ResultCachePairPayload,
    "fea": ResultCacheFeaPayload,
}
_REUSABLE_SWEEP: Final = frozenset({"pass", "fail"})
_WRITE_NEW: Final = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_STORE_FAILURES: Final = (OSError, StorageBusyError)
telemetry.bound(telemetry.CACHE_KIND, KINDS)


@dataclass(frozen=True)
class ResultCache:
    """The result cache of one project: ``<common_dir>/benchhand/<project_id>/result-cache/``, and the project's
    store lock, which every store takes. ``folder`` is below ``common_dir``."""

    common_dir: Path
    project_id: str
    folder: Path

    @classmethod
    def of(cls, store: Store, project_id: str) -> ResultCache:
        return cls(store.common_dir, project_id, project_store_dir(store, project_id) / RESULT_CACHE_DIR)

    def open(self, *, create: bool) -> int | None:
        """A descriptor of ``folder``, which the caller closes, each folder below ``common_dir`` opened with no link
        followed and, with ``create``, made when missing; None when one is missing. ``LinkedFolderError`` when one
        is a link or not a folder."""
        return open_folder_below(
            self.common_dir, self.folder.relative_to(self.common_dir).parts, create=create
        )


@dataclass(frozen=True)
class Hit:
    """A verified entry: the entry, its payload read as its kind's typed payload, and the picture's bytes, for a load
    case whose key document asks for one."""

    entry: Entry
    payload: Payload
    image: bytes | None = None


def reused_from(hit: Hit) -> CheckResultReusedFrom:
    """The version, commit and job that ran ``hit``'s result and stored it."""
    produced = hit.entry.produced
    return CheckResultReusedFrom(
        version=produced.version, version_commit=produced.version_commit, job=produced.job
    )


def receipt_row(hit: Hit) -> dict[str, Any]:
    """The receipt's ``reused_results`` row of ``hit`` (``store/receipt`` ``ReceiptReusedResult``): its kind, key
    and whole key document, the entry it came from, ``result-cache/<kind>/<key>``, the payload digest the lookup
    verified and the build that ran it, so the key recomputes from the version's source after the entry is evicted."""
    entry = hit.entry
    return {
        "kind": entry.kind,
        "key": entry.key,
        "key_document": entry.key_document.model_dump(mode="json", by_alias=True, exclude_none=True),
        "entry": f"{RESULT_CACHE_DIR}/{entry.kind}/{entry.key}",
        "payload_sha256": entry.payload_sha256,
        "reused_from": reused_from(hit).model_dump(mode="json", by_alias=True, exclude_none=True),
    }


@dataclass(frozen=True)
class Miss:
    """No entry stands in: none for the key, one that doesn't agree with the scene, one not reusable, or
    ``cache.entry_damaged`` saying why the one there doesn't."""

    finding: Finding | None = None


@dataclass(frozen=True)
class Stored:
    """What one store did: ``stored`` a new entry; ``replaced`` a damaged one, or one of another key document;
    ``kept`` the one there, with the same payload or already not reusable; ``conflict``: kept the one there, with
    another payload, and marked it not reusable; ``refused``, a result no entry can hold, or ``failed``, a write
    that couldn't finish, each with nothing reusable under the key. ``durable`` is False when what it did is in
    place but a sync after it failed, so a crash could still lose it: a lost entry costs a rerun."""

    kind: Kind
    key: str
    outcome: str
    durable: bool = True


@dataclass(frozen=True)
class Evicted:
    """What an eviction did: ``entries``, each ``<kind>/<key>`` that left the key namespace; ``swept``, each folder a
    crashed store or eviction left, or a kind folder over :data:`LISTING_CAP`, that it removed; ``failed``, each
    folder it couldn't remove whole."""

    entries: tuple[str, ...] = ()
    swept: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        return len(self.entries)


@dataclass
class Eviction:
    """What an eviction has done so far, as :class:`Evicted` names it; a caller of :func:`evict_held` keeps it when
    a failure stops the eviction."""

    entries: list[str] = field(default_factory=list)
    swept: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def done(self) -> Evicted:
        return Evicted(tuple(self.entries), tuple(self.swept), tuple(self.failed))


# keys


def result_key(document: KeyDocument) -> str:
    """The key of ``document``: the sha256 of the RFC 8785 bytes of its typed form, a sweep side's ``near`` left
    out. ``ValueError`` for a document that holds a number that isn't finite."""
    value = _plain(document.model_dump(mode="python", by_alias=True, exclude_none=True))
    if isinstance(document, SweepSideKeyDocument):
        value.pop("near")
    return canonical_sha256(typed(value))


def _plain(value: Any) -> Any:
    """``value`` with each enumeration member as its value, every number as Python holds it: the JSON form would
    write a NaN or an infinity as null, and :func:`typed` refuses one."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {name: _plain(each) for name, each in value.items()}
    if isinstance(value, list):
        return [_plain(each) for each in value]
    return value


def _payload_sha256(payload: Any) -> str:
    return canonical_sha256(typed(payload))


def _kind_of(document: KeyDocument) -> Kind:
    return document.kind


def _subject(document: KeyDocument) -> str:
    """The subject a pause point and a finding name: ``<joint>/<side>``, ``<a>+<b>`` or ``<pn>/<case>``."""
    if isinstance(document, SweepSideKeyDocument):
        return f"{document.joint.joint}/{document.side.value}"
    if isinstance(document, PairKeyDocument):
        return f"{document.a.occurrence}+{document.b.occurrence}"
    return f"{document.pn}/{document.load_case.id}"


def _cross(step: str, subject: str) -> None:
    point = f"result-cache.{step}({subject})"
    fault_point(point)
    pause(point)


# lookup


def lookup_sweep(cache: ResultCache, document: SweepSideKeyDocument, near_of: NearOf) -> Hit | Miss:
    """The verified entry of ``document``'s sweep side, reused only when ``near_of`` of its envelope gives exactly
    its ``near``; else a miss. ``document``'s own ``near`` isn't read."""

    def admits(hit: Hit) -> bool:
        assert isinstance(hit.entry, SweepSideCacheEntry) and isinstance(hit.payload, ResultCacheSweepPayload)
        try:
            near = near_of(hit.payload.subject.envelope or ())
            return (
                near is not None
                and _distinct(near)
                and _typed_near(near) == _typed_near(hit.entry.key_document.near)
            )
        except (ValueError, ArithmeticError):
            return False

    return _lookup(cache, document, admits)


def lookup_pair(cache: ResultCache, document: PairKeyDocument) -> Hit | Miss:
    """The verified entry of ``document``'s interference pair, else a miss."""
    return _lookup(cache, document, None)


def lookup_fea(cache: ResultCache, document: FeaCaseKeyDocument) -> Hit | Miss:
    """The verified entry of ``document``'s load case, with its picture when it asks for one, else a miss."""
    return _lookup(cache, document, None)


def _typed_near(occurrences: Sequence[ResultKeyOccurrence]) -> Any:
    """The typed form of ``occurrences`` in their order, as :func:`result_key` types a key document: a placement's
    ``-0.0`` or ``3`` is told from ``0.0`` or ``3.0``. ``ValueError`` for a number that isn't finite."""
    return typed(
        [_plain(each.model_dump(mode="python", by_alias=True, exclude_none=True)) for each in occurrences]
    )


def _near_sha256(occurrences: Sequence[ResultKeyOccurrence]) -> str:
    """The ``near_sha256`` of a sweep side's entry: the sha256 of the RFC 8785 bytes of its ``near``'s typed form."""
    return canonical_sha256(_typed_near(occurrences))


def _distinct(occurrences: Sequence[ResultKeyOccurrence]) -> bool:
    """Whether ``occurrences`` names each occurrence path once."""
    return len({each.occurrence for each in occurrences}) == len(occurrences)


def _bound(document: KeyDocument, payload: Mapping[str, Any]) -> bool:
    """Whether ``payload`` is the result of ``document``'s subject, checked when it is stored and when it is read: a
    sweep side's subject names its joint and side, with its ``moving`` the key document's and its ``engaged`` within
    its ``near``, named once each; a pair's row its two occurrences, in either order; a load case's report its
    part and case."""
    if isinstance(document, SweepSideKeyDocument):
        return _sweep_bound(document, payload.get("subject"))
    if isinstance(document, PairKeyDocument):
        row = payload.get("pair")
        pair = (row.get("a"), row.get("b")) if isinstance(row, Mapping) else ()
        return sorted(pair, key=str) == [document.a.occurrence, document.b.occurrence]
    report = payload.get("report")
    return isinstance(report, Mapping) and (report.get("part"), report.get("load_case")) == (
        document.pn,
        document.load_case.id,
    )


def _sweep_bound(document: SweepSideKeyDocument, subject: Any) -> bool:
    if not isinstance(subject, Mapping) or not _distinct(document.near):
        return False
    if (subject.get("joint"), subject.get("side")) != (document.joint.joint, document.side.value):
        return False
    moving, engaged = subject.get("moving"), subject.get("engaged")
    if not isinstance(moving, list) or not isinstance(engaged, list):
        return False
    near = {each.occurrence for each in document.near}
    return set(moving) == {each.occurrence for each in document.moving} and set(engaged) <= near


def _lookup(cache: ResultCache, document: KeyDocument, admits: Callable[[Hit], bool] | None) -> Hit | Miss:
    """The entry :func:`_found` gives, counted as a hit or a miss of its kind
    (:func:`~benchhand_core.telemetry.cache_lookup`)."""
    kind = _kind_of(document)
    found = _found(cache, document, admits, kind)
    telemetry.cache_lookup(kind, hit=isinstance(found, Hit))
    return found


def _found(
    cache: ResultCache, document: KeyDocument, admits: Callable[[Hit], bool] | None, kind: Kind
) -> Hit | Miss:
    subject = _subject(document)
    try:
        key = result_key(document)
    except ValueError:
        return Miss()  # no key, so no entry of it
    try:
        root = cache.open(create=False)
        kind_root = None if root is None else _open_kind(root, kind, create=False)
    except OSError as failure:
        return _damaged(
            kind, subject, key, f"{RESULT_CACHE_DIR}/{kind}/ can't be opened ({failure.strerror})"
        )
    if kind_root is None:
        return Miss()
    try:
        found = _lookup_in(kind_root, kind, key, subject)
    finally:
        os.close(kind_root)
    if isinstance(found, Hit) and admits is not None and not admits(found):
        return Miss()
    return found


def _open_kind(root: int, kind: Kind, *, create: bool) -> int | None:
    """The open kind folder of the open ``root``, closing ``root``."""
    try:
        return open_folder_below(root, [kind], create=create)
    finally:
        os.close(root)


def _lookup_in(kind_root: int, kind: Kind, key: str, subject: str) -> Hit | Miss:
    try:
        folder = os.open(key, FOLDER_FLAGS, dir_fd=kind_root)
    except FileNotFoundError:
        return Miss()
    except OSError as failure:
        return _damaged(kind, subject, key, f"its folder can't be opened ({failure.strerror})")
    try:
        _cross("reading", subject)
        if pending(folder):
            return Miss()
        data, entry, payload = _entry_in(folder, kind, key)
        if not entry.reusable or pending(folder):
            return Miss()
        _cross("verifying", subject)
        image = _image_of(folder, payload)
        if not still_published(kind_root, folder, key, data, lambda step: _cross(step, subject)):
            return Miss()
        return Hit(entry, payload, image)
    except FileNotFoundError as failure:
        return _damaged(kind, subject, key, f"{failure.filename or 'a file'} is missing")
    except (Damaged, OSError) as failure:
        return _damaged(kind, subject, key, _why(failure))
    finally:
        os.close(folder)


def _why(failure: Exception) -> str:
    if isinstance(failure, OSError):
        return f"a file can't be read ({failure.strerror})"
    return str(failure)


def _damaged(kind: Kind, subject: str, key: str, why: str) -> Miss:
    message = (
        f"{subject}: the result-cache entry {kind}/{key} doesn't stand in for it: {why}, so it runs again"
    )
    return Miss(info(ENTRY_DAMAGED, f"{RESULT_CACHE_DIR}/{kind}/{key}", message[:1000], subject=subject))


def _entry_in(folder: int, kind: Kind, key: str) -> tuple[bytes, Entry, Payload]:
    """The bytes of the open entry ``folder``'s ``entry.json``, the entry they hold and its typed payload, checked
    as ``kind``'s entry of ``key``, reusable or not, else :class:`Damaged`."""
    data = read_file(folder, ENTRY_FILE, None, ENTRY_CAPS[kind])
    value = _value_of(data)
    entry = _entry_of(data, value, kind)
    if entry.key != key:
        raise Damaged(f"its {ENTRY_FILE} is another key's entry")
    try:
        recorded = result_key(entry.key_document)
    except ValueError as failure:
        raise Damaged("its key document has no key") from failure
    if recorded != key:
        raise Damaged("its key document isn't its key's")
    if _payload_sha256(value["payload"]) != entry.payload_sha256:
        raise Damaged("its payload isn't the one its payload_sha256 records")
    if isinstance(entry, SweepSideCacheEntry) and (
        not _distinct(entry.key_document.near) or _near_sha256(entry.key_document.near) != entry.near_sha256
    ):
        raise Damaged("its near isn't the one its near_sha256 records")
    if not _bound(entry.key_document, value["payload"]):
        raise Damaged("its payload is another subject's result")
    return data, entry, _payload_of(value["payload"], kind)


def _value_of(data: bytes) -> Any:
    try:
        value = parse_arguments(data, ArgumentBounds(max_bytes=len(data) + 1, max_depth=ENTRY_DEPTH))
    except ArgumentsRefused as refused:
        raise Damaged(f"its {ENTRY_FILE} isn't strict JSON") from refused
    if violations(ENTRY_SCHEMA, value):
        raise Damaged(f"its {ENTRY_FILE} isn't a store/result-cache-entry record")
    return value


def _entry_of(data: bytes, value: Any, kind: Kind) -> Entry:
    if value.get("kind") != kind:
        raise Damaged(f"its {ENTRY_FILE} is a {value.get('kind')} entry, not a {kind} one")
    try:
        return ResultCacheEntry.model_validate_json(data, strict=True).root
    except ValidationError as failure:
        raise Damaged(f"its {ENTRY_FILE} isn't a store/result-cache-entry record") from failure


def _payload_of(payload: Any, kind: Kind) -> Payload:
    """The entry's payload as its kind's typed payload, read from JSON with no coercion, else :class:`Damaged`."""
    try:
        found = _PAYLOADS[kind].model_validate_json(json.dumps(payload), strict=True)
    except ValidationError as failure:
        raise Damaged(f"its payload isn't a {kind} payload") from failure
    assert isinstance(found, ResultCacheSweepPayload | ResultCachePairPayload | ResultCacheFeaPayload)
    return found


def _image_of(folder: int, payload: Payload) -> bytes | None:
    """The picture of a load case's entry, a regular PNG file of the entry of its recorded size and sha256, else
    :class:`Damaged`; None for an entry that holds none."""
    image = payload.image if isinstance(payload, ResultCacheFeaPayload) else None
    if image is None:
        return None
    data = read_as(folder, image.path, image.sha256, image.size, MAX_IMAGE_BYTES)
    if read_png(data) is None:
        raise Damaged(f"{image.path} isn't a whole PNG file")
    return data


# store


def store_sweep_sides(
    cache: ResultCache,
    reply: HookOutcome,
    documents: Mapping[tuple[str, str], SweepSideKeyDocument],
    produced: CheckResultReusedFrom,
) -> tuple[Stored, ...]:
    """Store each side of the ``joint_sweep`` ``reply`` that ``documents`` keys by (joint, side), once the reply's
    coverage is ``pass`` with no failure and an output its contract accepts: nothing at all from any other reply.
    A side is stored only as ``pass`` or ``fail``, and only when its ``moving`` equals its key document's, its
    ``engaged`` lies within its ``near`` and it has an envelope (design §5.6)."""
    output = _passing_output(reply, KernelJointSweepOutput)
    if output is None:
        return ()
    stored: list[Stored] = []
    for subject in output["values"]["subjects"]:
        document = documents.get((subject.get("joint"), subject.get("side")))
        if document is not None and _guarded(subject):
            payload = {"kernel": output["kernel"], "subject": subject}
            stored.append(_store(cache, document, payload, produced, None))
    return tuple(stored)


def _guarded(subject: Mapping[str, Any]) -> bool:
    """Whether a swept side may be stored: ``pass`` or ``fail``, with an envelope. Whether it is its key document's
    side is :func:`_bound`'s, which every store checks."""
    return subject.get("status") in _REUSABLE_SWEEP and bool(subject.get("envelope"))


def store_pairs(
    cache: ResultCache,
    reply: HookOutcome,
    documents: Mapping[tuple[str, str], PairKeyDocument],
    produced: CheckResultReusedFrom,
) -> tuple[Stored, ...]:
    """Store each pair row of the ``interference`` ``reply`` that ``documents`` keys by its two occurrences, sorted,
    once the reply's coverage is ``pass`` with no failure and an output its contract accepts: nothing at all from
    any other reply. A row is stored as the kernel gave it, and only for a pair the reply holds exactly one row of,
    counted by its unordered occurrences before anything is written: the judge credits no pair the reply holds two
    rows of, equal or not (:func:`~benchhand_core.checks.interference.interference_results`), so no later build may
    reuse one of them."""
    output = _passing_output(reply, KernelInterferenceOutput)
    if output is None:
        return ()
    rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in output["values"]["pairs"]:
        a, b = sorted((row["a"], row["b"]))
        rows.setdefault((a, b), []).append(row)
    stored: list[Stored] = []
    for pair, found in rows.items():
        document = documents.get(pair)
        if document is not None and len(found) == 1:
            payload = {"kernel": output["kernel"], "pair": found[0]}
            stored.append(_store(cache, document, payload, produced, None))
    return tuple(stored)


def _passing_output(reply: HookOutcome, model: type[BaseModel]) -> dict[str, Any] | None:
    """The raw output of ``reply`` when its coverage is ``pass``, it has no failure and its output is one ``model``
    accepts, read from JSON with no coercion; else None. Checked before anything is taken from it (bhn-8aikd)."""
    if reply.coverage != PASS or reply.failure is not None or reply.result is None:
        return None
    raw = reply.result.get("output")
    if not isinstance(raw, dict):
        return None
    try:
        model.model_validate_json(json.dumps(raw, allow_nan=False), strict=True)
    except (ValidationError, ValueError):
        return None
    return raw


def store_fea_case(
    cache: ResultCache,
    document: FeaCaseKeyDocument,
    report: AnalysisReport,
    image: bytes | None,
    produced: CheckResultReusedFrom,
) -> Stored:
    """Store ``report``, the load case's, only when it ``converged``, with ``image``, its PNG picture, exactly when
    the key document asks for one: ``refused`` for any other, with nothing stored. The entry's files are synced."""
    key = _key_or_blank(document)
    if report.status is not AnalysisStatus.converged or document.images != (image is not None):
        return Stored("fea", key, "refused")
    payload: dict[str, Any] = {"report": report.model_dump(mode="json", by_alias=True, exclude_none=True)}
    if image is not None:
        if read_png(image) is None:
            return Stored("fea", key, "refused")
        payload["image"] = {
            "path": IMAGE_FILE,
            "sha256": hashlib.sha256(image).hexdigest(),
            "size": len(image),
        }
    return _store(cache, document, payload, produced, image)


def _key_or_blank(document: KeyDocument) -> str:
    try:
        return result_key(document)
    except ValueError:
        return ""


def _store(
    cache: ResultCache,
    document: KeyDocument,
    payload: dict[str, Any],
    produced: CheckResultReusedFrom,
    image: bytes | None,
) -> Stored:
    """Store ``payload`` under ``document``'s key: ``refused`` when no entry holds it, ``failed`` when a write
    fails, each with no entry under the key."""
    kind = _kind_of(document)
    try:
        key = result_key(document)
        value = _entry_value(key, document, payload, produced)
    except ValueError:
        return Stored(kind, _key_or_blank(document), "refused")
    try:
        outcome, durable = _write(cache, _Write(kind, key, _subject(document), value, image))
    except _STORE_FAILURES:
        return Stored(kind, key, "failed")
    return Stored(kind, key, outcome, durable)


def _entry_value(
    key: str, document: KeyDocument, payload: dict[str, Any], produced: CheckResultReusedFrom
) -> dict[str, Any]:
    """The ``entry.json`` value of ``payload`` under ``key``, which the entry schema accepts within its kind's cap,
    else ``ValueError``."""
    kind = _kind_of(document)
    if not _bound(document, payload):
        raise ValueError(f"this {kind} result isn't its key document's subject's")
    value = {
        "format": ENTRY_FORMAT,
        "kind": kind,
        "key": key,
        "key_document": document.model_dump(mode="json", by_alias=True, exclude_none=True),
        "payload_sha256": _payload_sha256(payload),
        "reusable": True,
        "produced": {**produced.model_dump(mode="json", exclude_none=True), "at": _now()},
        "payload": payload,
    }
    if isinstance(document, SweepSideKeyDocument):
        value["near_sha256"] = _near_sha256(document.near)
    if violations(ENTRY_SCHEMA, value):
        raise ValueError(f"no result-cache entry holds this {kind} result")
    if len(_bytes(value)) > ENTRY_CAPS[kind]:
        raise ValueError(f"a {kind} result-cache entry is over {ENTRY_CAPS[kind]} bytes")
    return value


def _now() -> str:
    """The UTC time now, to the millisecond, as ``produced.at`` records it: eviction orders entries by it."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _bytes(value: Any) -> bytes:
    """``entry.json``'s bytes: JSON that keeps each number's type and sign, so the key document and payload read
    back with the key and payload sha256 they were stored under."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _unreusable(value: Any) -> bytes:
    return _bytes({**value, "reusable": False})


@dataclass(frozen=True)
class _Write:
    kind: Kind
    key: str
    subject: str
    value: dict[str, Any]
    image: bytes | None

    @property
    def synced(self) -> bool:
        """Whether its files are synced: a load case's are; a sweep side's or a pair's skip it (design §3)."""
        return self.kind == "fea"


def _write(cache: ResultCache, write: _Write) -> tuple[str, bool]:
    """Write ``write`` to a temporary folder claimed under the store lock, then place it under the lock: what
    :func:`_place` did, and whether the sync after it, of a load case's, finished."""
    root = cache.open(create=True)
    if root is None:  # create makes each missing folder, so only a folder removed meanwhile gives none
        raise FileNotFoundError(cache.folder)
    kind_root = _open_kind(root, write.kind, create=True)
    if kind_root is None:
        raise FileNotFoundError(cache.folder / write.kind)
    temporary = f"{STORE_PREFIX}{new_ulid()}"
    try:
        folder = claim(cache.common_dir, cache.project_id, kind_root, temporary)
        try:
            _write_files(folder, cache.folder / write.kind / temporary, write)
            _cross("entry_written", write.subject)
            with hold_store_lock(cache.common_dir, cache.project_id):
                outcome = _place(kind_root, temporary, write)
            try:  # placed: a failure from here on leaves what _place did, just not synced
                if write.synced:
                    sync_fd(kind_root)
                _cross("renamed", write.subject)
            except _STORE_FAILURES:
                return outcome, False
            return outcome, True
        finally:
            remove_at(
                kind_root, temporary
            )  # under the folder's flock, so no eviction takes it for a crashed store's
            os.close(folder)
    finally:
        remove_at(kind_root, temporary)
        os.close(kind_root)


def _write_files(folder: int, temporary: Path, write: _Write) -> None:
    files = [] if write.image is None else [(IMAGE_FILE, write.image)]
    files.append((ENTRY_FILE, _bytes(write.value)))
    for name, data in files:
        if write.synced:
            write_new_at(folder, temporary / name, data)
        else:
            _write_plain(folder, name, data)


def _write_plain(folder: int, name: str, data: bytes) -> None:
    """Write the new file ``name`` of the open ``folder``, with no fsync: a torn one fails its entry's checks."""
    descriptor = os.open(name, _WRITE_NEW, 0o644, dir_fd=folder)
    with os.fdopen(descriptor, "wb") as file:
        file.write(data)


def _place(kind_root: int, temporary: str, write: _Write) -> str:
    """Rename ``temporary`` to ``write``'s key in the open ``kind_root``, under the store lock, never over anything
    there, else settle what is there: a pending mark is finished and kept; a damaged entry, or one of another key
    document, is replaced; one not reusable is kept; one with the same payload is kept; one with another payload is
    kept and marked not reusable (``conflict``)."""
    key = write.key
    if published(kind_root, temporary, key):
        return "stored"
    if _finished_pending(kind_root, write):
        return "kept"
    found = _existing(kind_root, write)
    if found is None:
        return _replace(kind_root, temporary, key)
    if found["key_document"] != write.value["key_document"]:
        return _replace(kind_root, temporary, key)
    if not found["reusable"] or found["payload_sha256"] == write.value["payload_sha256"]:
        return "kept"
    mark_unreusable(
        kind_root,
        key,
        _unreusable(found),
        lambda: _cross("conflict_pending", write.subject),
    )
    return "conflict"


def _existing(kind_root: int, write: _Write) -> dict[str, Any] | None:
    """The value of the sound entry at ``write``'s key, reusable or not, else None for a damaged one."""
    try:
        folder = os.open(write.key, FOLDER_FLAGS, dir_fd=kind_root)
    except OSError:
        return None
    try:
        data, _, payload = _entry_in(folder, write.kind, write.key)
        _image_of(folder, payload)
        return _value_of(data)
    except (Damaged, OSError):
        return None
    finally:
        os.close(folder)


def _replace(kind_root: int, temporary: str, key: str) -> str:
    displaced = f".displaced-{new_ulid()}"
    os.rename(key, displaced, src_dir_fd=kind_root, dst_dir_fd=kind_root)
    os.rename(temporary, key, src_dir_fd=kind_root, dst_dir_fd=kind_root)
    remove_at(kind_root, displaced)
    return "replaced"


def _finished_pending(kind_root: int, write: _Write) -> bool:
    """Whether the entry at ``write``'s key holds a pending conflict record, which a killed store left: then the
    mark is finished when its ``entry.json`` reads, and left pending, still a miss, when it doesn't."""
    try:
        folder = os.open(write.key, FOLDER_FLAGS, dir_fd=kind_root)
    except OSError:
        return False  # what _existing finds tells what is there
    try:
        if not pending(folder):
            return False
        try:
            data, _, _ = _entry_in(folder, write.kind, write.key)
        except (Damaged, OSError):
            return True
        finish_mark(folder, _unreusable(_value_of(data)))
        return True
    finally:
        os.close(folder)


# eviction


@dataclass(frozen=True)
class _Surveyed:
    """An entry folder as eviction finds it: damaged, or its group, its age and its bytes."""

    kind: Kind
    name: str
    group: tuple[str, ...] | None = None
    at: tuple[datetime, str] | None = None
    size: int = 0


def evict(cache: ResultCache, keep: int = KEEP, cap: int = TOTAL_CAP) -> Evicted:
    """Evict entries, under the store lock, as :func:`evict_held` does. Nothing is removed when ``result-cache/``
    doesn't exist. ``LinkedFolderError`` when a folder on the way to it is a link, ``StorageBusyError`` when the
    store lock isn't free in time."""
    root = cache.open(create=False)
    if root is None:
        return Evicted()
    try:
        progress = Eviction()
        with hold_store_lock(cache.common_dir, cache.project_id):
            evict_held(root, progress, keep, cap)
        return progress.done()
    finally:
        os.close(root)


def evict_held(root: int, progress: Eviction, keep: int = KEEP, cap: int = TOTAL_CAP) -> None:
    """Evict, for a caller that holds the project's store lock, in ``root``, the open ``result-cache/`` folder: each
    damaged entry, each past the ``keep`` newest of its group by ``produced.at``, then the oldest until the rest hold
    at most ``cap`` bytes; each first moved out of the key namespace, then removed. Also removes what a crashed store
    or eviction left, and a kind folder that lists more than :data:`LISTING_CAP` names, whole. An ``OSError`` that
    stops it leaves ``progress`` holding what was done before."""
    surveyed: list[_Surveyed] = []
    opened: dict[Kind, int] = {}
    try:
        for kind in KINDS:
            folder = _open_listed(root, kind, progress)
            if folder is not None:
                opened[kind] = folder
                surveyed.extend(_surveys(folder, kind))
        _cross_selected()
        chosen = _chosen(surveyed, keep, cap)
        for kind, folder in opened.items():
            keys = sorted(each.name for each in chosen if each.kind == kind)
            _evict_kind(folder, kind, keys, progress)
        _sweep_left(root, progress, "")
    finally:
        for folder in opened.values():
            os.close(folder)


def _cross_selected() -> None:
    fault_point("result-cache.evict_selected")
    pause("result-cache.evict_selected")


def _open_listed(root: int, kind: Kind, progress: Eviction) -> int | None:
    """The open kind folder ``kind`` of ``root``, None when it is missing; one that lists more than
    :data:`LISTING_CAP` names is moved out and removed whole, and gives None."""
    folder = open_folder_below(root, [kind])
    if folder is None:
        return None
    if _within_listing_cap(folder):
        return folder
    os.close(folder)
    hidden = f"{EVICT_PREFIX}{new_ulid()}"
    os.rename(kind, hidden, src_dir_fd=root, dst_dir_fd=root)
    progress.swept.append(kind)  # out of the key namespace: its entries miss
    sync_fd(root)
    if remove_bounded(root, hidden) is False:
        progress.failed.append(hidden)
    return None


def _within_listing_cap(folder: int) -> bool:
    with os.scandir(folder) as listing:
        for count, _ in enumerate(listing, 1):
            if count > LISTING_CAP:
                return False
    return True


def _surveys(folder: int, kind: Kind) -> Iterator[_Surveyed]:
    for name in sorted(os.listdir(folder)):
        if not name.startswith("."):
            yield _survey(folder, kind, name)


def _survey(kind_root: int, kind: Kind, name: str) -> _Surveyed:
    """The entry folder ``name``: damaged when its files don't verify, reusable or not, or its ``at`` names no
    instant; else its group, age and bytes."""
    try:
        folder = os.open(name, FOLDER_FLAGS, dir_fd=kind_root)
    except OSError:
        return _Surveyed(kind, name)
    try:
        data, entry, payload = _entry_in(folder, kind, name)
        image = _image_of(folder, payload)
        at = datetime.fromisoformat(entry.produced.at)  # the schema takes a :60 second and a 30 February
    except (Damaged, ValueError, OSError):
        return _Surveyed(kind, name)
    finally:
        os.close(folder)
    size = len(data) + (0 if image is None else len(image))
    return _Surveyed(kind, name, _group(entry), (at, entry.produced.job), size)


def _group(entry: Entry) -> tuple[str, ...]:
    """What eviction keeps the newest entries of: (joint, side), the pair's occurrences, or (pn, case)."""
    document = entry.key_document
    if isinstance(document, SweepSideKeyDocument):
        return "sweep", document.joint.joint, document.side.value
    if isinstance(document, PairKeyDocument):
        return "pair", document.a.occurrence, document.b.occurrence
    return "fea", document.pn, document.load_case.id


def _chosen(surveyed: Sequence[_Surveyed], keep: int, cap: int) -> list[_Surveyed]:
    """The entries to evict: each damaged one, each past the ``keep`` newest of its group, and then the oldest of
    the rest until they hold at most ``cap`` bytes."""
    chosen = [each for each in surveyed if each.group is None or each.at is None]
    groups: dict[tuple[str, ...], list[_Surveyed]] = {}
    for each in surveyed:
        if each.group is not None and each.at is not None:
            groups.setdefault(each.group, []).append(each)
    kept: list[_Surveyed] = []
    for rows in groups.values():
        ordered = sorted(rows, key=_age, reverse=True)
        kept.extend(ordered[:keep])
        chosen.extend(ordered[keep:])
    total = sum(each.size for each in kept)
    for each in sorted(kept, key=_age):
        if total <= cap:
            break
        chosen.append(each)
        total -= each.size
    return chosen


def _age(surveyed: _Surveyed) -> tuple[datetime, str]:
    assert surveyed.at is not None
    return surveyed.at


def _evict_kind(folder: int, kind: Kind, keys: Sequence[str], progress: Eviction) -> None:
    _sweep_left(folder, progress, f"{kind}/")
    entries: list[str] = []
    failed: list[str] = []
    try:
        moved = moved_out(folder, keys, entries, failed)
    finally:  # a sync that fails after some renames still counts them
        progress.entries.extend(f"{kind}/{key}" for key in entries)
        progress.failed.extend(f"{kind}/{key}" for key in failed)
    progress.failed.extend(f"{kind}/{hidden}" for hidden in moved if remove_at(folder, hidden) is False)


def _sweep_left(folder: int, progress: Eviction, prefix: str) -> None:
    """Remove each folder of the open ``folder`` an earlier eviction moved out, a bounded part of it per call, and
    each temporary folder of a store that no process holds, which a crash left."""
    for name in sorted(os.listdir(folder)):
        if name.startswith(EVICT_PREFIX) or abandoned(folder, name):
            removed = remove_bounded(folder, name)
            if removed is not None:
                (progress.swept if removed else progress.failed).append(f"{prefix}{name}")
