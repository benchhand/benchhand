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
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchhand.flags import FLAGS
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    build_chain,
)
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.migrate import Migration, MigrationStatus
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.project_setup import SetupResult, setup
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staged_results import write_staged_result
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.verify import BYTES_ABSENT

from .checks import (
    CHECKS,
    VERSION,
    FindingKey,
    StagedInventory,
    direct_verification,
    disagreement,
    seal_differences,
    sealed_paths,
    staged_inventory,
    storage_choice,
    tracking_differences,
)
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


@dataclass(frozen=True)
class ChainCall:
    """One call through the chain (`--through-chain`): the tool, the envelope's status, verdict and finding codes,
    whether the wire envelope validates against the tool's bundled output schema, and the job it started. It holds
    no payload value and no message, so it can't hold a value from the record (constitution X)."""

    step: str
    tool: str
    status: str
    verdict: str | None
    finding_codes: tuple[str, ...]
    valid: bool
    job_id: str | None = None
    seconds: float = 0.0


@dataclass
class Run:
    """One run's folders and what each step leaves for the next."""

    record_copy: Path
    work: Path
    convert: bool
    steps: list[Step] = field(default_factory=list)
    conversion_refused: str = ""  # the refusals a convert went ahead under, as `code path` entries
    build_digest: str = ""
    staged: StagedInventory | None = None  # what the seal must publish, read before it runs
    before_edit: bytes = b""
    calls: list[ChainCall] = field(default_factory=list)  # the calls of `--through-chain`, in order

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
class RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    home: Path | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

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
        RunInputs(root), defined_flags={flag.key for flag in FLAGS}, enabled_flags=()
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


def _folder_kind(path: str) -> str:
    _, marker, below = path.partition("/record/")
    return below.split("/")[0] if marker and "/" in below else "-"


def _also(differences: list[str]) -> str:
    """The differences a step found, each after `; `, or nothing."""
    return "".join(f"; {difference}" for difference in differences if difference)


def _tally(found: Counter[FindingKey]) -> str:
    """The findings counted by code, severity and the folder kind of the record path, `-` for another path."""
    by_kind: Counter[tuple[str, str, str]] = Counter()
    for (code, severity, path), n in found.items():
        by_kind[(code, severity, _folder_kind(path))] += n
    return (
        ", ".join(
            f"{code} {severity} in {kind} x{n}" for (code, severity, kind), n in sorted(by_kind.items())
        )
        or "none"
    )


# --- the steps ----------------------------------------------------------------------------------------------------


def copy(run: Run) -> Outcome:
    shutil.copytree(run.record_copy, run.project / "design", symlinks=True)
    return True, f"{len(snapshot(run.project))} record files in design/"


def convert(run: Run) -> Outcome:
    result: Migration = convert_prototype(run.record_copy, run.project, write_refused=True, scratch=run.work)
    refusals = [f"{finding.code} {finding.path}" for finding in result.refusals]
    if result.status is MigrationStatus.refused:
        run.conversion_refused = "; ".join(refusals) or "a refusal with no finding"
    return True, (
        f"migrate {result.status.value}, {len(result.changes)} changes, {len(refusals)} refusals"
        f"{': ' + '; '.join(refusals) if refusals else ''}; {len(snapshot(run.project))} record files in design/"
    )


def _main_line(project: Path) -> str:
    """The record's `storage.main_line`, `main` when it records none or its product record doesn't parse; the setup
    then refuses that record."""
    try:
        data = parse_yaml((project / documents.PRODUCT.path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "main"
    storage = data.get("storage") if isinstance(data, dict) else None
    main_line = storage.get("main_line") if isinstance(storage, dict) else None
    return main_line if isinstance(main_line, str) and main_line else "main"


def repository(run: Run) -> Outcome:
    main_line = _main_line(run.project)
    _git(run.project, "init", "-q", "-b", main_line)
    _git(run.project, "add", "-A")
    _git(run.project, "commit", "-q", "-m", "the record copy")
    named = "main" if main_line == "main" else "the record's main line"
    return True, f"commit {_git(run.project, 'rev-parse', '--short', 'HEAD').strip()} on {named}"


def _choice(project: Path) -> SealedBinaries | None:
    """The record's storage choice, or None when its product record can't be read; the setup then refuses it."""
    try:
        return storage_choice(project)
    except (OSError, ValueError, RecordError):
        return None


def setup_step(run: Run) -> Outcome:
    """The storage setup, on a record under the `ignored` storage choice alone: the run's commit and clone checks
    judge that choice only, so a record that sets `lfs` or `git` stops here."""
    choice = _choice(run.project)
    if choice not in (None, SealedBinaries.ignored):
        return False, f"storage_run checks only the ignored storage choice; the record sets {choice.value}"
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
    carried = result.folder.is_dir() and result.carried
    return carried, (
        f"staged checks/{subject}, carried in the database: {result.carried}"
        f"{'' if carried else f', findings {_codes(result.findings)}'}"
    )


def seal_step(run: Run) -> Outcome:
    """The seal, judged by what it published: the version manifest must list what was staged, and each carried
    result must hold the staged result's files and inputs, byte for byte."""
    run.staged = staged_inventory(run.layout, JOB_ID, SUBJECTS)
    outcome = seal(run.layout)
    if not isinstance(outcome, SealOutcome):
        return False, f"refused: {_codes(outcome.findings)}"
    carried = tuple(entry.subject for entry in outcome.carried)
    differences = seal_differences(run.project, run.staged, run.build_digest)
    expected = (
        outcome.version == "v1"
        and outcome.build_digest == run.build_digest
        and carried == SUBJECTS
        and not outcome.not_carried
        and outcome.staging_removed == (JOB_ID,)
        and not differences
    )
    return expected, (
        f"{outcome.version}, manifest {outcome.manifest_sha256[:12]}, {len(carried)} carried, "
        f"{len(outcome.not_carried)} not carried, staging removed {len(outcome.staging_removed)}, "
        f"{len(outcome.inputs)} inputs read, findings {_codes(outcome.findings)}; "
        f"published as staged: {'; '.join(differences) or 'yes'}"
    )


def _expected_bundles(not_assessed: bool) -> tuple[tuple[str, str], ...]:
    version = Verdict.not_assessed if not_assessed else Verdict.pass_
    return ((VERSION, version.value), *((f"{CHECKS}/{subject}", Verdict.pass_.value) for subject in SUBJECTS))


def _judged(root: Path, call_id: str, absent: Counter[FindingKey]) -> Outcome:
    """`version.verify` through the chain, judged by the storage service's own verification: the envelope must
    agree with it, and it must give exactly the `absent` findings, each bundle's verdict following from them."""
    shown, seconds = _verify(root, call_id)
    direct = direct_verification(root)
    differs = disagreement(shown, direct)
    verdict = Verdict.not_assessed if absent else Verdict.pass_
    expected = (
        shown.status is EnvelopeStatus.ok
        and shown.verdict is verdict
        and not differs
        and direct.findings == absent
        and direct.bundles == _expected_bundles(bool(absent))
    )
    return expected, f"{_shown(shown, seconds)}; storage findings {_tally(direct.findings)}{_also([differs])}"


def _passed(root: Path, call_id: str) -> Outcome:
    return _judged(root, call_id, Counter())


def edit(run: Run) -> Outcome:
    path = run.project / EDITED
    run.before_edit = path.read_bytes()
    path.write_bytes(run.before_edit + EDIT)
    sealed = run.project / ".benchhand/sealed/versions/v1/record/product.yaml"
    unchanged = sealed.read_bytes() == run.before_edit
    return unchanged, f"one record file changed; its sealed snapshot unchanged: {unchanged}"


def commit(run: Run) -> Outcome:
    """The commit, judged by what git then tracks under `.benchhand/`: sealed paths and the managed files only;
    every record snapshot file and all the other sealed text; no generated binary, as `ignored` says."""
    _git(run.project, "add", "-A")
    _git(run.project, "commit", "-q", "-m", "a sealed version")
    tracked = frozenset(
        path for path in _git(run.project, "ls-files", "-z", "--", ".benchhand").split("\0") if path
    )
    stray = [path for path in tracked if path not in MANAGED and not path.startswith(".benchhand/sealed/")]
    sealed = sealed_paths(run.project, SUBJECTS)
    differences = tracking_differences(sealed, tracked)
    return not stray and not differences, (
        f"committed; git tracks {len(tracked)} paths under .benchhand/: "
        f"{len(sealed.snapshots & tracked)} of {len(sealed.snapshots)} record snapshot files, "
        f"{len(sealed.text & tracked)} of {len(sealed.text)} other sealed text files, "
        f"{len(sealed.binaries & tracked)} of {len(sealed.binaries)} generated binaries under ignored, "
        f"{len(stray)} outside sealed/ and the managed files"
        f"{_also(differences)}"
    )


def clone(run: Run) -> Outcome:
    _git(run.work, "clone", "-q", str(run.project), str(run.clone))
    present = (run.clone / VERSION / "manifest.json").is_file()
    return present, f"cloned; the sealed manifest is in the clone: {present}"


def verify_clone(run: Run) -> Outcome:
    """Text and record snapshots verify. Each generated binary is absent, as `ignored` leaves it, exactly one
    `version.bytes_absent` info on its path, and the verdict is `not_assessed`."""
    binaries = sealed_paths(run.clone, SUBJECTS).binaries
    absent = Counter((BYTES_ABSENT, "info", path) for path in binaries)
    return _judged(run.clone, "verify-clone", absent)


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


class WorkFolderRefused(ValueError):
    """The work folder can't take a run: it exists, or it lies inside the record copy, which a run only reads."""


def start(record_copy: Path, work: Path, convert_record: bool) -> Run:
    """A run on `record_copy` in `work`, which is created last: both paths are resolved and checked before anything is
    written, so a refused run leaves the record copy and the disk as they were."""
    source, folder = record_copy.resolve(), work.resolve()
    if folder.exists():
        raise WorkFolderRefused(f"the work folder {folder} exists already")
    if folder == source or source in folder.parents:
        raise WorkFolderRefused(f"the work folder {folder} lies inside the record copy {source}")
    folder.mkdir(parents=True)
    return Run(source, folder, convert_record)


def standard_steps() -> tuple[tuple[str, StepAction], ...]:
    """The steps after the first, with their actions: the Phase 2 run. `--through-chain` gives its own list."""
    return tuple((name, ACTIONS[name]) for name in STEPS)


def run(
    record_copy: Path,
    work: Path,
    *,
    convert_record: bool,
    report: Callable[[Step], None] = lambda _step: None,
    steps: tuple[tuple[str, StepAction], ...] | None = None,
) -> Run:
    """Every step in order on a copy of `record_copy` under `work`, which must not exist yet; `report` sees each
    step as it ends. The run stops at the first step whose outcome isn't the expected one. `steps` are the steps
    after the first, the standard ones unless the caller gives its own."""
    state = start(record_copy, work, convert_record)
    first: tuple[str, StepAction] = ("convert", convert) if convert_record else ("copy", copy)
    for name, action in (first, *(standard_steps() if steps is None else steps)):
        if not _step(state, name, action, report):
            break
    return state
