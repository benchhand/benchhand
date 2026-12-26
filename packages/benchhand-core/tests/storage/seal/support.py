# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the seal tests share: a project with its staged build, its sealed versions and the helpers that seal and read them back."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import sqlite3
import subprocess
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any
from unittest import mock

import yaml
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind, VersionPart
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.storage import staging
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.ignores import restore_managed_files
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, SealRefused
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.state import _SIDECAR_SUFFIXES

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


STL = b"solid arm\nendsolid arm\n"


STL_SHA = hashlib.sha256(STL).hexdigest()


REPORT = b'{"mass_g": 41}'


PART = b"pn: LMP-0001\nmake_buy: make\n"


DATASHEET = b"%PDF-1.4 a datasheet\n"


RESULT = b'{"check": "static", "status": "pass"}'


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, check=True)


def _product(storage: dict[str, Any] | None = None) -> bytes:
    """The contract's first valid product example, with `storage` as given."""
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if storage is not None:
        product["storage"] = storage
    return yaml.safe_dump(product, sort_keys=False).encode()


def _build(  # noqa: PLR0913 - one build, each keyword its own variation
    layout: ProjectLayout,
    job_id: str = "job-1",
    *,
    minute: int = 0,
    note: str | None = None,
    copy: bool = False,
    result: bool = True,
    lock: ProjectLock | None = None,
) -> str:
    """A completed staged build of the record as it stands: one text output, one STL from the object store, and one
    hand-made check result in `results/`. `note` pads the part's entry in `build.json`; `copy` makes the build copy the
    STL, as it does where the file system can't link. `result` False leaves `results/` empty. `lock` is the project
    lock of a caller that holds it."""
    source = layout.root.parent / f"{job_id}.stl"
    source.write_bytes(STL)
    sha256 = FilesystemObjectStore(layout).put(source)
    writer = BuildWriter.start(layout, job_id, lock)
    writer.write_output("metrics/report.json", REPORT)
    no_link = OSError(errno.EXDEV, "Cross-device link")
    with mock.patch.object(staging.os, "link", side_effect=no_link) if copy else contextlib.nullcontext():
        writer.link_binary(sha256, "parts/LMP-0001.stl")
    part: dict[str, Any] = {"outputs": ["parts/LMP-0001.stl"]}
    if note is not None:
        part["note"] = note
    digest = writer.complete(
        snapshot(layout.root),
        {"LMP-0001": VersionPart.model_validate(part)},
        completed_at=datetime(2026, 11, 28, 9, minute, tzinfo=UTC),
        lock=lock,
    )
    if result:
        staged = layout.staged_build(job_id) / "results/checks/LMP-0001/result.json"
        staged.parent.mkdir(parents=True)
        staged.write_bytes(RESULT)
    return digest


def _result_bytes(layout: ProjectLayout, job_id: str = "job-1") -> bytes:
    """The staged check result, read from `results/`, where a refused seal hands it back."""
    return (layout.staged_build(job_id) / "results/checks/LMP-0001/result.json").read_bytes()


def _jcs_sha256(raw: bytes) -> str:
    """The RFC 8785 sha256 of `raw`, by the standard library alone: for ASCII strings and integers, sorted keys and no
    whitespace are RFC 8785."""
    return hashlib.sha256(
        json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _sealed(outcome: SealOutcome | SealRefused) -> SealOutcome:
    assert isinstance(outcome, SealOutcome), outcome
    return outcome


def _refused(outcome: SealOutcome | SealRefused) -> SealRefused:
    assert isinstance(outcome, SealRefused), outcome
    return outcome


def _assert_record_changed(refused: SealRefused, changed: str) -> None:
    """The seal refused because the record changed under it, and the refusal names `changed`."""
    assert [(f.code, f.subject) for f in refused.findings] == [("version.record_changed", "design/")]
    assert changed in refused.findings[0].message


def _tree(folder: Path) -> dict[str, bytes | None]:
    """Every entry below `folder` by relative path: a file's bytes, None for a folder."""
    if not folder.exists():
        return {}
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(folder.rglob("*"))
    }


def _versions(layout: ProjectLayout) -> list[str]:
    folder = layout.sealed_root / "versions"
    return sorted(entry.name for entry in folder.iterdir()) if folder.exists() else []


def _git_project(layout: ProjectLayout, choice: SealedBinaries | None = None) -> None:
    """The project as a repository on its main line `trunk`, with the managed files restored for `choice`."""
    storage = {"main_line": "trunk"} | ({} if choice is None else {"sealed_binaries": choice.value})
    (layout.design / "product.yaml").write_bytes(_product(storage))
    _git(layout.root, "init", "-q", "-b", "trunk")
    _git(layout.root, "commit", "-q", "--allow-empty", "-m", "first")
    restore_managed_files(layout, choice)


# Carry-forward (bhn-9fx2; FR-056, FR-057, FR-059, FR-062; research R7; SC-011).

PRODUCT_SHA = hashlib.sha256(_product()).hexdigest()


def _check(  # noqa: PLR0913 - one staged result, each argument its own field
    layout: ProjectLayout,
    digest: str,
    subject: str,
    *,
    job_id: str = "job-1",
    kind: BundleKind = BundleKind.checks,
    inputs: dict[str, str] | None = None,
    binaries: dict[str, str] | None = None,
) -> str:
    """A check result written by benchhand's staged-result writer; the sha256 of its staged manifest."""
    written = write_staged_result(
        layout,
        FilesystemObjectStore(layout),
        job_id=job_id,
        build_digest=digest,
        kind=kind,
        subject=subject,
        files={"result.json": RESULT},
        inputs={"design/product.yaml": PRODUCT_SHA} if inputs is None else inputs,
        binaries=binaries,
    )
    assert written.carried
    return written.manifest_sha256


def _staged_rows(layout: ProjectLayout) -> list[tuple[str, str]]:
    connection = sqlite3.connect(layout.state_database)
    try:
        return connection.execute(
            "SELECT kind, subject FROM staged_results ORDER BY kind, subject"
        ).fetchall()
    finally:
        connection.close()


STATE_FILES = ("state.sqlite", *("state.sqlite" + suffix for suffix in _SIDECAR_SUFFIXES))
