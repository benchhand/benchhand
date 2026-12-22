# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project layout: the one source of every zone path (spec 003, research R13).

A project has three zones. `design/` holds the authored record, `releases/<REV>/` the releases, and
`.benchhand/` every piece of machine data. The prototype's record root `hw/` is named only when the
caller passes `legacy_record=True`. No edge passes it: the `record-migration` flag that decided it is removed
(owner, 2026-12-21), and the parameter stays for the prototype read paths below it, which only tests reach.

The layout names paths and touches nothing on disk. Its readers contain a path with `storage.inside`.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import ContractViolation, validate
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind

_DESIGN = "design"
_RELEASES = "releases"
_MACHINE = ".benchhand"
_LEGACY_RECORD = "hw"

_CONTRACTS = "https://benchhand.dev/contracts"
_JOB_ID = f"{_CONTRACTS}/jobs/job.schema.json#/$defs/JobId"
_VERSION = f"{_CONTRACTS}/record/common.schema.json#/$defs/version"
_SHA256 = f"{_CONTRACTS}/record/common.schema.json#/$defs/sha256"
# The label claim's name carries the first 12 hex digits of the version manifest digest, its
# manifest_sha256 (data-model.md:113, research R9).
_SHA12 = re.compile(r"[0-9a-f]{12}")
_VERSION_LABEL = r"v[1-9][0-9]*"


def _component(value: str, what: str) -> str:
    """Return `value` if it names exactly one folder entry, so a joined path stays in its zone."""
    if not value or value in {".", ".."} or "/" in value or "\\" in value or "\0" in value:
        raise ValueError(f"{what} must be one path component, got {value!r}")
    return value


def _matching(value: str, schema: str, what: str) -> str:
    """Return `value` if it matches the contract scalar `schema`.

    A job id that matches `JobId` can't start with a dot, so no build folder can take the name of a
    `.seal-*` assembly or a `.removing-*` folder (FR-022, research R6).
    """
    try:
        validate(schema, value)
    except ContractViolation:
        raise ValueError(f"{what} must match {schema}, got {value!r}") from None
    return value


def _job(job_id: str) -> str:
    return _matching(job_id, _JOB_ID, "a job id")


def _label(label: str) -> str:
    return _matching(label, _VERSION, "a version label")


def _sha256(digest: str) -> str:
    return _matching(digest, _SHA256, "an object digest")


@dataclass(frozen=True)
class ProjectLayout:
    """Every zone path of one project, rooted at `root`."""

    root: Path
    legacy_record: bool = False

    # The authored zone and the releases zone.

    @property
    def design(self) -> Path:
        return self.root / _DESIGN

    @property
    def releases(self) -> Path:
        return self.root / _RELEASES

    def release(self, rev: str) -> Path:
        return self.releases / _component(rev, "a release revision")

    @property
    def legacy_root(self) -> Path | None:
        """The prototype record root `hw/`, read only, or None with the `record-migration` flag off."""
        return self.root / _LEGACY_RECORD if self.legacy_record else None

    # The machine zone, `.benchhand/`.

    @property
    def machine(self) -> Path:
        return self.root / _MACHINE

    @property
    def managed_gitignore(self) -> Path:
        return self.machine / ".gitignore"

    @property
    def managed_gitattributes(self) -> Path:
        return self.machine / ".gitattributes"

    @property
    def managed_files(self) -> tuple[Path, Path]:
        return (self.managed_gitignore, self.managed_gitattributes)

    @property
    def lock(self) -> Path:
        """The project lock file (FR-069)."""
        return self.machine / "lock"

    @property
    def state_database(self) -> Path:
        """The default database path; the edge's state directory moves it out of the project (FR-042)."""
        return self.machine / "state.sqlite"

    # A state directory, the edge's state directory variable, outside every zone.

    def state_subfolder(self, state_dir: Path) -> Path:
        """`<state_dir>/<32 hex>/`, this project's subfolder of a state directory (FR-042, research R11).

        The name is the first 32 hex digits of the sha256 of `root`, so `root` must be the resolved absolute
        project path; the caller resolves it, because the layout touches nothing on disk.
        """
        if not self.root.is_absolute():
            raise ValueError(f"a state subfolder needs the resolved absolute project path, got {self.root!r}")
        return state_dir / hashlib.sha256(os.fsencode(self.root)).hexdigest()[:32]

    def state_project_file(self, state_dir: Path) -> Path:
        """`<state_dir>/<32 hex>/project`, which records the project path the subfolder belongs to (FR-042)."""
        return self.state_subfolder(state_dir) / "project"

    def moved_state_database(self, state_dir: Path) -> Path:
        """`<state_dir>/<32 hex>/state.sqlite`, the database a state directory moves out of the project."""
        return self.state_subfolder(state_dir) / self.state_database.name

    @property
    def sealed_root(self) -> Path:
        return self.machine / "sealed"

    def sealed(self, kind: BundleKind) -> Path:
        return self.sealed_root / BundleKind(kind).value

    def sealed_version(self, label: str) -> Path:
        return self.sealed(BundleKind.versions) / _label(label)

    def label_claim(self, label: str, sha12: str) -> Path:
        """`versions/<V>.<sha12>.claim.json`, the claim a seal takes on a label (research R9).

        `sha12` is the first 12 hex digits of the version manifest digest, the claim's `manifest_sha256`.
        """
        if not _SHA12.fullmatch(sha12):
            raise ValueError(f"a claim's digest prefix must be 12 lowercase hex digits, got {sha12!r}")
        return self.sealed(BundleKind.versions) / f"{_label(label)}.{sha12}.claim.json"

    @property
    def objects(self) -> Path:
        return self.machine / "objects"

    @property
    def object_files(self) -> Path:
        return self.objects / "sha256"

    def object_file(self, sha256: str) -> Path:
        return self.object_files / _sha256(sha256)

    @property
    def object_pins(self) -> Path:
        return self.objects / "pins"

    def object_pin(self, holder: str, sha256: str) -> Path:
        # The one-component guard keeps the holder inside pins/.
        return self.object_pins / _component(holder, "a pin holder") / _sha256(sha256)

    @property
    def staging(self) -> Path:
        return self.machine / "staging"

    def staged_build(self, job_id: str) -> Path:
        return self.staging / _job(job_id)

    def staged_build_manifest(self, job_id: str) -> Path:
        """`build.json`, the staged build's complete mark, written last (FR-022)."""
        return self.staged_build(job_id) / "build.json"

    def seal_intent(self, job_id: str) -> Path:
        """`seal.json`, written before the seal's commit point (FR-060, research R6)."""
        return self.staged_build(job_id) / "seal.json"

    def removing_build(self, job_id: str) -> Path:
        """`.removing-<job-id>/`, a stale build folder spec 004's start is removing; never a build (FR-022)."""
        return self.staging / f".removing-{_job(job_id)}"

    def staged_results(self, job_id: str) -> Path:
        return self.staged_build(job_id) / "results"

    def taken_results(self, job_id: str) -> Path:
        return self.staged_build(job_id) / "results.taken"

    def seal_assembly(self, pid: int, identity: str) -> Path:
        return self.staging / f".seal-{int(pid)}-{_component(identity, 'a seal identity')}"

    def work(self, unit: str) -> Path:
        return self.machine / "work" / _component(unit, "a work unit")

    @property
    def exports(self) -> Path:
        """`exports/`, the generated STL and 3MF output of `model.export` (spec 016, FR-065); not sealed."""
        return self.machine / "exports"

    def export(self, label: str) -> Path:
        """`exports/<V>/`, where `model.export` writes the meshes of version `<V>`."""
        return self.exports / _label(label)

    def staged_export(self, job_id: str) -> Path:
        """`exports/<job-id>/`, where `model.export` writes the meshes of the staged build of job `<job-id>`. A job
        id that reads as a version label is refused, so a build can't share a folder with a sealed version."""
        name = _job(job_id)
        if re.fullmatch(_VERSION_LABEL, name):
            raise ValueError(
                f"a job id that reads as a version label has no exports folder of its own: {name!r}"
            )
        return self.exports / name

    @property
    def logs(self) -> Path:
        return self.machine / "logs"

    @property
    def audit_logs(self) -> Path:
        return self.logs / "audit"

    @property
    def job_logs(self) -> Path:
        return self.logs / "jobs"

    @property
    def rules(self) -> Path:
        return self.machine / "rules"

    @property
    def flow(self) -> Path:
        return self.machine / "flow"

    @property
    def jobs(self) -> Path:
        return self.machine / "jobs"

    def job_fence(self, job_id: str) -> Path:
        return self.jobs / f"{_job(job_id)}.fence"
