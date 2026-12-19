# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The run: the storage services on a record copy in a temporary git repository, one step at a time. Each step
gives an outcome and whether it is the expected one; the run stops at the first that isn't. An outcome holds
counts, codes, verdicts and digests, never a value from the record (constitution X)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchhand.flags import FLAGS
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import Product
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import CallContext, CallState, Envelope, Surface, build_chain
from benchhand_core.record import documents
from benchhand_core.record.migrate import Migration, MigrationStatus
from benchhand_core.record.store import document_from_text
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.project_setup import SetupResult, setup
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.version_verify import verify_version_bundles

from .convert import convert_prototype

IDENTITY = (
    "-c",
    "user.name=storage_run",
    "-c",
    "user.email=storage-run@example.invalid",
    "-c",
    "commit.gpgsign=false",
)
GIT_SECONDS = 900  # a commit of a large record copy hashes every byte of it
JOB_ID = "storage-run-1"
SUBJECTS = ("storage-run-a", "storage-run-b")
BINARY = "parts/storage-run.stl"
EDIT = b"\n# edited by storage_run\n"
EDITED = "design/product.yaml"  # the one record file setup requires, so every record has it
MANAGED = (".benchhand/.gitignore", ".benchhand/.gitattributes")
STEPS = (
    "repository",
    "setup",
    "build",
    "result-1",
    "result-2",
    "seal",
    "verify",
    "edit",
    "verify-after-edit",
    "commit",
    "clone",
    "verify-clone",
    "git-status",
)
"""The steps after the first, which is `copy`, or `convert` with `--convert-prototype`, in order."""


@dataclass(frozen=True)
class Step:
    name: str
    expected: bool
    outcome: str
    seconds: float


@dataclass
class Run:
    """One run's folders and what each step leaves for the next."""

    record_copy: Path
    work: Path
    convert: bool
    steps: list[Step] = field(default_factory=list)
    conversion_refused: str = ""  # the refusals a convert went ahead under, as `code path` entries
    build_digest: str = ""
    before_edit: bytes = b""

    @property
    def project(self) -> Path:
        return self.work / "project"

    @property
    def clone(self) -> Path:
        return self.work / "clone"

    @property
    def layout(self) -> ProjectLayout:
        return ProjectLayout(self.project)

    @property
    def stopped_at(self) -> str | None:
        return next((step.name for step in self.steps if not step.expected), None)


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    home: Path | None = None

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


Outcome = tuple[bool, str]


def _git(folder: Path, *args: str) -> str:
    environ = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    done = subprocess.run(
        ["git", "-C", str(folder), *IDENTITY, *args],
        capture_output=True,
        check=True,
        env=environ,
        timeout=GIT_SECONDS,
    )
    return done.stdout.decode()


def _porcelain(root: Path) -> list[str]:
    """What git offers to add or commit, one path per entry, untracked files each by name."""
    raw = _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    return sorted(entry[3:] for entry in raw.split("\0") if entry)


def _codes(findings: Any) -> str:
    return ", ".join(sorted({finding.code for finding in findings})) or "none"


def _verify(root: Path, call_id: str) -> tuple[Envelope, float]:
    """`version.verify` of v1 through the shipped registry, wiring and chain, and the call's own seconds."""
    _registry, chain = build_chain(
        _RunInputs(root), defined_flags={flag.key for flag in FLAGS}, enabled_flags=()
    )
    context = CallContext(
        project_root=root,
        session_id="storage-run",
        call_id=call_id,
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    started = time.perf_counter()
    shown = chain.call("version.verify", json.dumps({"version": "v1"}).encode(), context)
    return shown, time.perf_counter() - started


def _shown(shown: Envelope, seconds: float) -> str:
    bundles = (shown.payload or {}).get("bundles") or []
    verdicts = ", ".join(f"{bundle['verdict']}" for bundle in bundles)
    return (
        f"status {shown.status.value}, verdict {shown.verdict.value if shown.verdict else None}, "
        f"bundles [{verdicts}], findings {_codes(shown.findings)}, call {seconds:.3f} s"
    )


def storage_findings(root: Path) -> Counter[tuple[str, str, str]]:
    """The findings of v1's verification by the storage service itself, counted by code, severity and the folder
    kind of the record path, `-` for another path. A large record's envelope is cut to the chain's fallback result,
    which holds none of them, so the steps judge these."""
    layout = ProjectLayout(root)
    product: Product = document_from_text(documents.PRODUCT, (root / EDITED).read_text(encoding="utf-8"))
    choice = product.storage.sealed_binaries if product.storage else None
    found = verify_version_bundles(layout, version="v1", sealed_binaries=choice)
    return Counter((f.code, f.severity.value, _folder_kind(f.path)) for f in found.findings)


def _folder_kind(path: str | None) -> str:
    _, marker, below = (path or "").partition("/record/")
    return below.split("/")[0] if marker and "/" in below else "-"


def _tally(found: Counter[tuple[str, str, str]]) -> str:
    return (
        ", ".join(f"{code} {severity} in {kind} x{n}" for (code, severity, kind), n in sorted(found.items()))
        or "none"
    )


# --- the steps ----------------------------------------------------------------------------------------------------


def copy(run: Run) -> Outcome:
    shutil.copytree(run.record_copy, run.project / "design", symlinks=True)
    return True, f"{len(snapshot(run.project))} record files in design/"


def convert(run: Run) -> Outcome:
    result: Migration = convert_prototype(run.record_copy, run.project)
    refusals = [f"{finding.code} {finding.path}" for finding in result.refusals]
    if result.status is MigrationStatus.refused:
        run.conversion_refused = "; ".join(refusals) or "a refusal with no finding"
    return True, (
        f"migrate {result.status.value}, {len(result.changes)} changes, {len(refusals)} refusals"
        f"{': ' + '; '.join(refusals) if refusals else ''}; {len(snapshot(run.project))} record files in design/"
    )


def repository(run: Run) -> Outcome:
    _git(run.project, "init", "-q", "-b", "main")
    _git(run.project, "add", "-A")
    _git(run.project, "commit", "-q", "-m", "the record copy")
    return True, f"commit {_git(run.project, 'rev-parse', '--short', 'HEAD').strip()} on main"


def setup_step(run: Run) -> Outcome:
    result = setup(run.layout)
    if not isinstance(result, SetupResult):
        return False, f"refused: {_codes(result.findings)}"
    return True, f"set up: findings {_codes(result.findings)}"


def build(run: Run) -> Outcome:
    """A build by the staged-build writer, not a kernel: one text output and one generated binary."""
    layout = run.layout
    store = FilesystemObjectStore(layout)
    writer = BuildWriter.start(layout, JOB_ID)
    writer.write_output("metrics/report.json", json.dumps({"written_by": "storage_run"}).encode())
    source = run.work / "storage-run.stl"
    source.write_bytes(b"solid storage_run\nendsolid storage_run\n")
    writer.link_binary(store.put(source), BINARY)
    run.build_digest = writer.complete(snapshot(layout.root), completed_at=datetime.now(UTC))
    return len(run.build_digest) == 64, f"build digest {run.build_digest[:12]}"


def _result(run: Run, subject: str) -> Outcome:
    product = (run.project / EDITED).read_bytes()
    result = write_staged_result(
        run.layout,
        FilesystemObjectStore(run.layout),
        job_id=JOB_ID,
        build_digest=run.build_digest,
        kind=BundleKind.checks,
        subject=subject,
        files={"result.json": json.dumps({"subject": subject, "status": "pass"}).encode()},
        inputs={EDITED: hashlib.sha256(product).hexdigest()},
    )
    return result.folder.is_dir(), f"staged checks/{subject}, carried in the database: {result.carried}"


def seal_step(run: Run) -> Outcome:
    outcome = seal(run.layout)
    if not isinstance(outcome, SealOutcome):
        return False, f"refused: {_codes(outcome.findings)}"
    carried = tuple(entry.subject for entry in outcome.carried)
    expected = (
        outcome.version == "v1"
        and outcome.build_digest == run.build_digest
        and carried == SUBJECTS
        and not outcome.not_carried
        and outcome.staging_removed == (JOB_ID,)
    )
    return expected, (
        f"{outcome.version}, manifest {outcome.manifest_sha256[:12]}, {len(carried)} carried, "
        f"{len(outcome.not_carried)} not carried, staging removed {len(outcome.staging_removed)}, "
        f"{len(outcome.inputs)} inputs read, findings {_codes(outcome.findings)}"
    )


def _passed(root: Path, call_id: str) -> Outcome:
    shown, seconds = _verify(root, call_id)
    found = storage_findings(root)
    expected = shown.status is EnvelopeStatus.ok and shown.verdict is Verdict.pass_ and not found
    return expected, f"{_shown(shown, seconds)}; storage findings {_tally(found)}"


def edit(run: Run) -> Outcome:
    path = run.project / EDITED
    run.before_edit = path.read_bytes()
    path.write_bytes(run.before_edit + EDIT)
    sealed = run.project / ".benchhand/sealed/versions/v1/record/product.yaml"
    unchanged = sealed.read_bytes() == run.before_edit
    return unchanged, f"one record file changed; its sealed snapshot unchanged: {unchanged}"


def commit(run: Run) -> Outcome:
    """What git offers under `.benchhand/` is sealed text, record snapshots and the managed files only."""
    offered = [path for path in _porcelain(run.project) if path.startswith(".benchhand/")]
    stray = [path for path in offered if path not in MANAGED and not path.startswith(".benchhand/sealed/")]
    snapshots = sum(1 for path in offered if path.startswith(".benchhand/sealed/versions/v1/record/"))
    binaries = _generated_binaries(run.project)
    offered_binaries = len(set(offered) & set(binaries))
    _git(run.project, "add", "-A")
    _git(run.project, "commit", "-q", "-m", "a sealed version")
    return not stray, (
        f"git offered {len(offered)} paths under .benchhand/: {snapshots} record snapshot files, "
        f"{offered_binaries} of {len(binaries)} generated binaries, {len(stray)} outside sealed/ and the "
        "managed files; committed"
    )


def _generated_binaries(root: Path) -> list[str]:
    manifest = json.loads((root / ".benchhand/sealed/versions/v1/manifest.json").read_bytes())
    return sorted(
        f".benchhand/sealed/versions/v1/{key}"
        for key in manifest.get("binaries") or ()
        if not key.startswith("record/")
    )


def clone(run: Run) -> Outcome:
    _git(run.work, "clone", "-q", str(run.project), str(run.clone))
    present = (run.clone / ".benchhand/sealed/versions/v1/manifest.json").is_file()
    return present, f"cloned; the sealed manifest is in the clone: {present}"


def verify_clone(run: Run) -> Outcome:
    """Text and record snapshots verify; each absent generated binary is info and not assessed, never a pass."""
    shown, seconds = _verify(run.clone, "verify-clone")
    found = storage_findings(run.clone)
    only_absent = all(key[:2] == ("version.bytes_absent", "info") for key in found)
    verdict = Verdict.not_assessed if found else Verdict.pass_
    expected = shown.status is EnvelopeStatus.ok and only_absent and shown.verdict is verdict
    return expected, f"{_shown(shown, seconds)}; storage findings {_tally(found)}"


def git_status(run: Run) -> Outcome:
    original, cloned = _porcelain(run.project), _porcelain(run.clone)
    return not original and not cloned, f"original: {len(original)} entries; clone: {len(cloned)} entries"


StepAction = Callable[[Run], Outcome]
ACTIONS: dict[str, StepAction] = {
    "repository": repository,
    "setup": setup_step,
    "build": build,
    "result-1": lambda run: _result(run, SUBJECTS[0]),
    "result-2": lambda run: _result(run, SUBJECTS[1]),
    "seal": seal_step,
    "verify": lambda run: _passed(run.project, "verify"),
    "edit": edit,
    "verify-after-edit": lambda run: _passed(run.project, "verify-after-edit"),
    "commit": commit,
    "clone": clone,
    "verify-clone": verify_clone,
    "git-status": git_status,
}


def _step(run: Run, name: str, action: StepAction, report: Callable[[Step], None]) -> bool:
    started = time.perf_counter()
    try:
        expected, outcome = action(run)
    except Exception as error:  # noqa: BLE001 - a step that raises is an unexpected outcome, reported by its type
        code = getattr(error, "code", None)  # a storage error's finding code, such as StagingError's
        expected, outcome = (
            False,
            f"raised {type(error).__name__}{f' ({code})' if isinstance(code, str) else ''}",
        )
    step = Step(name, expected, outcome, time.perf_counter() - started)
    run.steps.append(step)
    report(step)
    return expected


def run(
    record_copy: Path,
    work: Path,
    *,
    convert_record: bool,
    report: Callable[[Step], None] = lambda _step: None,
) -> Run:
    """Every step in order on a copy of `record_copy` under `work`, which must not exist yet; `report` sees each
    step as it ends. The run stops at the first step whose outcome isn't the expected one."""
    work.mkdir(parents=True)
    state = Run(record_copy.resolve(), work.resolve(), convert_record)
    first: tuple[str, StepAction] = ("convert", convert) if convert_record else ("copy", copy)
    for name, action in (first, *((name, ACTIONS[name]) for name in STEPS)):
        if not _step(state, name, action, report):
            break
    return state
