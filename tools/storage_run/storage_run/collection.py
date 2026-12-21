# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The collection gate (spec 003 Phase 4 review gate, bead bhn-mol-9jv.6): a seal, garbage collection that keeps and
removes the right objects, a second seal and a second collection, on a record copy.

The run seals `v1` as the Phase 2 run does, then plants four objects in the store: the sealed binary, made old and
left with a link count of 1 (a bundle that holds a copy, as FR-033's fallback leaves it), so only its manifest keeps
it; an old object that nothing names; a young one that nothing names; and an old one that nothing names but a second
hard link outside the store holds. Collection must remove the old unnamed one and keep the other three. A second
seal publishes `v2`, which shares one binary with `v1`, and runs its own collection (FR-068): a fifth object, old
and named by nothing, is planted just before it and must be gone after, and the two guarded objects must stay.
Then the extra link goes and the young object ages, and the next collection must remove exactly those two, with
both versions verifying throughout.

There are no borrowed-part roots to show: part sourcing isn't built, so `collect` has none (bead bhn-t5xe). Every
outcome is a count or a code, never a value from the record (constitution X)."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.storage.collection import MIN_AGE_SECONDS, collect
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.version_verify import verify_version_bundles

from .run import ACTIONS, Outcome, Run, Step, _codes, _step, convert, copy, start
from .run import BINARY as BINARY_PATH

SECOND_JOB = "storage-run-2"
SECOND_BINARY = "parts/storage-run-2.stl"
SHARED_BYTES = (
    b"solid storage_run\nendsolid storage_run\n"  # the bytes the Phase 2 build writes to BINARY_PATH
)
BACKDATE = MIN_AGE_SECONDS * 2
COLLECT_STEPS = ("repository", "setup", "build", "result-1", "result-2", "seal")
"""The Phase 2 steps this run reuses, after its first."""


def _backdate(path: Path) -> None:
    """Make the object at `path` two collection ages old; its other names share the inode, so they age too."""
    then = time.time() - BACKDATE
    os.utime(path, (then, then))


def _stored(run: Run) -> set[str]:
    return {entry.name for entry in os.scandir(run.layout.object_files) if len(entry.name) == 64}


def _links(run: Run, sha256: str) -> int:
    return os.lstat(run.layout.object_file(sha256)).st_nlink


def _verified(run: Run) -> tuple[bool, str]:
    """Every sealed version's bundles verify with no finding, under the `ignored` storage choice."""
    found = verify_version_bundles(run.layout, sealed_binaries=SealedBinaries.ignored)
    clean = bool(found.bundles) and not found.findings and not any(b.findings for b in found.bundles)
    return clean, f"{len(found.bundles)} bundles verified, findings {_codes(found.findings)}"


def _sealed_binary(run: Run) -> str:
    """The sha256 the sealed `v1` manifest lists for the Phase 2 build's binary."""
    manifest = json.loads((run.project / ".benchhand/sealed/versions/v1/manifest.json").read_bytes())
    return str(manifest["files"][f"build/{BINARY_PATH}"])


def _as_a_copy(path: Path) -> None:
    """Replace the bundle's hard link with a copy of its bytes: what the store leaves where a link can't be made."""
    temporary = path.with_name(path.name + ".copy")
    shutil.copyfile(path, temporary)
    os.replace(temporary, path)


@dataclass
class Gate:
    """The objects the run plants and watches, by sha256, across its steps."""

    run: Run
    cited: str = ""
    old: str = ""
    young: str = ""
    linked: str = ""
    orphan: str = ""

    @property
    def extra_link(self) -> Path:
        return self.run.work / "extra-link"

    def _stray(self, name: str, content: bytes) -> str:
        source = self.run.work / name
        source.write_bytes(content)
        sha256 = FilesystemObjectStore(self.run.layout).put(source)
        source.unlink()
        return sha256

    def plant(self) -> Outcome:
        run = self.run
        self.cited = _sealed_binary(run)
        linked_before = _links(run, self.cited)
        _as_a_copy(run.project / ".benchhand/sealed/versions/v1/build" / BINARY_PATH)
        self.old = self._stray("old", b"storage_run stray, old and named by nothing\n")
        self.young = self._stray("young", b"storage_run stray, young and named by nothing\n")
        self.linked = self._stray("linked", b"storage_run stray, old, named by nothing, linked elsewhere\n")
        os.link(run.layout.object_file(self.linked), self.extra_link)
        for sha256 in (self.cited, self.old, self.linked):
            _backdate(run.layout.object_file(sha256))
        links = [_links(run, sha256) for sha256 in (self.cited, self.old, self.young, self.linked)]
        verified, shown = _verified(run)
        return links == [1, 1, 1, 2] and verified, (
            f"{len(_stored(run))} objects stored; sealed binary had {linked_before} links, now a copy; link counts "
            f"cited/old/young/linked {'/'.join(map(str, links))}; {shown}"
        )

    def _kept(self, names: dict[str, str]) -> dict[str, bool]:
        return {label: self.run.layout.object_file(sha256).is_file() for label, sha256 in names.items()}

    def collect(self) -> Outcome:
        run = self.run
        before = _stored(run)
        result = collect(run.layout)
        kept = self._kept({"cited": self.cited, "old": self.old, "young": self.young, "linked": self.linked})
        verified, shown = _verified(run)
        expected = (
            result.removed == (self.old,)
            and not result.findings
            and kept == {"cited": True, "old": False, "young": True, "linked": True}
            and _links(run, self.linked) == 2
            and verified
        )
        return expected, (
            f"removed {len(result.removed)} of {len(before)} objects, findings {_codes(result.findings)}; kept "
            f"cited by manifest: {kept['cited']}, young: {kept['young']}, linked elsewhere: {kept['linked']}; "
            f"old and named by nothing kept: {kept['old']}; {len(_stored(run))} stored; {shown}"
        )

    def _second_build(self) -> str:
        layout = self.run.layout
        store = FilesystemObjectStore(layout)
        writer = BuildWriter.start(layout, SECOND_JOB)
        writer.write_output("metrics/report.json", json.dumps({"written_by": "storage_run", "n": 2}).encode())
        for name, content in (
            ("shared.stl", SHARED_BYTES),
            ("second.stl", b"solid second\nendsolid second\n"),
        ):
            (self.run.work / name).write_bytes(content)
        writer.link_binary(store.put(self.run.work / "shared.stl"), BINARY_PATH)
        writer.link_binary(store.put(self.run.work / "second.stl"), SECOND_BINARY)
        return writer.complete(snapshot(layout.root), completed_at=datetime.now(UTC))

    def seal_again(self) -> Outcome:
        run = self.run
        before = _stored(run)
        self.orphan = self._stray("orphan", b"storage_run stray, old, named by nothing, left for the seal\n")
        _backdate(run.layout.object_file(self.orphan))
        digest = self._second_build()
        outcome = seal(run.layout)
        if not isinstance(outcome, SealOutcome):
            return False, f"refused: {_codes(outcome.findings)}"
        kept = self._kept(
            {"orphan": self.orphan, "old": self.old, "young": self.young, "linked": self.linked}
        )
        added = _stored(run) - before
        verified, shown = _verified(run)
        expected = (
            outcome.version == "v2"
            and outcome.build_digest == digest
            and outcome.staging_removed == (SECOND_JOB,)
            and not outcome.findings
            and kept == {"orphan": False, "old": False, "young": True, "linked": True}
            and len(added) == 1
            and self.cited in _stored(run)
            and verified
        )
        return expected, (
            f"{outcome.version}, {len(added)} new object, the shared binary stored once with "
            f"{_links(run, self.cited)} links, staging removed {len(outcome.staging_removed)}, "
            f"findings {_codes(outcome.findings)}; the seal's own collection removed the orphan planted before it "
            f"(kept: {kept['orphan']}) and spared young: {kept['young']}, linked elsewhere: {kept['linked']}; "
            f"{len(_stored(run))} stored; {shown}"
        )

    def release(self) -> Outcome:
        self.extra_link.unlink()
        for sha256 in (self.young, self.linked):
            _backdate(self.run.layout.object_file(sha256))
        links = _links(self.run, self.linked)
        return links == 1, f"the extra link is gone (link count {links}) and the young object is old now"

    def collect_again(self) -> Outcome:
        run = self.run
        before = _stored(run)
        result = collect(run.layout)
        gone = {self.young, self.linked}
        verified, shown = _verified(run)
        expected = (
            set(result.removed) == gone
            and not result.findings
            and _stored(run) == before - gone
            and self.cited in _stored(run)
            and verified
        )
        return expected, (
            f"removed {len(result.removed)} of {len(before)} objects, findings {_codes(result.findings)}; the "
            f"shared binary, named by both versions, is kept; {len(_stored(run))} stored; {shown}"
        )

    def actions(self) -> dict[str, Callable[[Run], Outcome]]:
        steps: dict[str, Callable[[], Outcome]] = {
            "plant": self.plant,
            "collect": self.collect,
            "seal-again": self.seal_again,
            "release": self.release,
            "collect-again": self.collect_again,
        }
        return {name: (lambda _run, action=action: action()) for name, action in steps.items()}


def run_collection(
    record_copy: Path,
    work: Path,
    *,
    convert_record: bool,
    report: Callable[[Step], None] = lambda _step: None,
) -> Run:
    """Every step in order on a copy of `record_copy` under `work`, which must not exist yet; the run stops at the
    first step whose outcome isn't the expected one."""
    state = start(record_copy, work, convert_record)
    gate = Gate(state)
    first = ("convert", convert) if convert_record else ("copy", copy)
    actions = {name: ACTIONS[name] for name in COLLECT_STEPS} | gate.actions()
    for name, action in (first, *actions.items()):
        if not _step(state, name, action, report):
            break
    return state
