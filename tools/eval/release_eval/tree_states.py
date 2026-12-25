# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The damaged trees of F6 and the git states of F7 (spec 017 FR-032, FR-034, FR-036, FR-048, US6; plan R8, R9).

Each example makes a fresh copy of the seeded project and brings it into its state, then calls each runnable tool
of one tool family on it, judged on O1 to O5 and O7, and on O6 on the sampled example, on a twin copy brought into
the same state.

F6 damages the copy with plain file operations: it truncates a file at an offset, makes one unreadable
(``chmod 000``), empties one, replaces one with a folder, leaves a stale ``.benchhand/lock`` whose holder was
killed, or leaves a half-written temporary file beside its target. The copy first gets a current recheck stamp,
with the approved gate decision whose assessment it records, so an undamaged verify passes and a damaged stamp
can't hide behind a missing one. The recheck tools read git
blobs, so a damage to a record file in the working tree never reaches them: the content damages go to the stamp,
the one file they read from the working tree, and a half-written temporary file goes beside a record file, where
they list it as a stray file. A call that changes a damaged file loses data, and a public passing verdict over a
damaged one is a wrong pass: both are P0, and the data loss is reported first.

F7 builds each git state with real ``git`` in the copy, which has its own ``.git``. The harness runs git with the
inherited ``GIT_*`` variables cleared and ``GIT_CEILING_DIRECTORIES`` at the copy's parent, so its discovery never
leaves the copy. A tool runs git its own way, and its discovery can climb into an enclosing repository, so a
no-repository copy that sits under one isn't run: the cell stops, naming that repository. A call that changes
``.git`` fails O5 at P0. Each state is checked to have been reached, by what git itself reports, before a tool
runs.

Each call is also judged on the literal result its state gives: its status, its finding codes and its verdict.

Every path the harness damages, edits or deletes is resolved against the cell's scratch root first, and one that
resolves outside is refused before anything changes (FR-048)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_contracts.models.record.recheck_stamp_schema import (
    RecheckStamp,
)
from benchhand_core.codes import CODES
from benchhand_core.recheck.git import GitRefusal, RecheckGit
from benchhand_core.recheck.stamp import (
    assessment_sha256,
    pinned_assessment,
    read_pinned_blobs,
    reformed_assessment,
)
from benchhand_core.record.evidence.paths import SEALED_ROOTS
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.model import Decision
from benchhand_core.record.store import save_decision
from hypothesis import strategies as st

from release_eval.boundary import Caller, ProjectCopies, call_results, first_code, worst
from release_eval.budget import Deadline
from release_eval.fuzz import CaseSite, Judged, first_failure
from release_eval.oracles import (
    O6_SAMPLE_EVERY,
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    TreeChange,
    changed_paths,
    deterministic,
    refusal_leaves_no_trace,
    tree_snapshot,
)
from release_eval.runner import resolve_in_scratch

LOCK_FILE = ".benchhand/lock"
"""The project lock's file (spec 003 FR-069)."""
STAMP_FILE = ".benchhand/recheck.json"
"""The recheck stamp, the one file the recheck tools read from the working tree: their other inputs are git blobs."""
STAMP_VERSION = "v1"
STAMP_DECISION = "DR-099"
"""The approved gate decision a planted stamp names, staged in the copy with the digest of the assessment."""
SEALED_MANIFEST = f"hw/versions/{STAMP_VERSION}/manifest.json"
SEALED_MANIFEST_BYTES = b'{\n "files": {},\n "parts": {},\n "version": "v1"\n}'
"""The version a planted stamp binds, and the sealed manifest the copy stages for it: verify checks the stamp's
version digest against the sha256 of that file in the index."""
READ_FILES = frozenset({STAMP_FILE})
"""The files whose damage reaches a runnable tool, so a passing verdict over one is wrong."""
GIT_FOLDER = ".git"
GIT_IDENTITY = ("-c", "user.name=benchhand-eval", "-c", "user.email=eval@benchhand.invalid")
GIT_DATE = "2026-01-01T00:00:00+00:00"
"""The author and committer date of every commit the harness makes, so a twin copy's commits get the same ids."""
GIT_SECONDS = 60.0
OFFSET_LIMIT = 1 << 16
"""The largest offset a damage draws; a truncation cuts at the offset modulo the file's size."""


class DamageKind(StrEnum):
    truncate = "truncate"
    unreadable = "unreadable"
    empty = "empty"
    directory = "directory"
    stale_lock = "stale_lock"
    half_written_temporary = "half_written_temporary"


CONTENT_DAMAGES = frozenset(
    {DamageKind.truncate, DamageKind.unreadable, DamageKind.empty, DamageKind.directory}
)
"""The damages that leave a record file unreadable as it was: a call must leave the file alone, and no check over
it may pass."""


class GitState(StrEnum):
    mid_merge = "mid_merge"
    mid_rebase = "mid_rebase"
    detached_head = "detached_head"
    stale_index_lock = "stale_index_lock"
    shallow_clone = "shallow_clone"
    untracked_design = "untracked_design"
    no_repository = "no_repository"


READABLE_GIT_STATES = frozenset({GitState.detached_head, GitState.stale_index_lock, GitState.shallow_clone})
"""The states whose committed record git still gives whole: a check over the others may not pass."""


class MalformedStateError(ValueError):
    """An example that names no damage or git state the cell can build, such as a shrunk input: its oracles stay
    unobserved."""


class EnclosingRepositoryError(RuntimeError):
    """The no-repository copy sits under a repository that a tool's own git discovery would find (FR-048)."""


@dataclass(frozen=True)
class Prepared:
    """What a copy's state asks of the call: the paths it must leave alone, and whether a passing verdict is wrong."""

    kept: tuple[str, ...] = ()
    pass_is_wrong: bool = False


Prepare = Callable[[Path, Any], Prepared]
"""Make a fresh copy at a root and bring it into the example's state."""


def fresh_copy(scratch_root: Path, seed: Path, root: Path) -> None:
    """Replace ``root`` with a copy of ``seed``, links kept as links; ``root`` is resolved in scratch first."""
    if root.exists() or root.is_symlink():
        shutil.rmtree(resolve_in_scratch(scratch_root, root))
    shutil.copytree(seed, root, symlinks=True)


# F6 tree damage


@dataclass(frozen=True)
class Damage:
    kind: DamageKind
    file: str
    """The project-relative file it damages: the lock file for a stale lock."""
    offset: int = 0


def _damage(item: Any, files: Collection[str]) -> Damage:
    kind = item.get("kind") if isinstance(item, Mapping) else None
    if not isinstance(kind, str) or kind not in DamageKind.__members__:
        raise MalformedStateError(f"no damage kind in {item!r}")
    kind = DamageKind(kind)
    offset = item.get("offset", 0)
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise MalformedStateError(f"no offset in {item!r}")
    if kind is DamageKind.stale_lock:
        return Damage(kind, LOCK_FILE, offset)
    if item.get("file") not in files:
        raise MalformedStateError(f"no record file in {item!r}")
    return Damage(kind, item["file"], offset)


def parse_damages(value: Any, files: Collection[str]) -> list[Damage]:
    """The damages of an F6 example, each on its own file; a malformed example raises ``MalformedStateError``."""
    items = value.get("damages") if isinstance(value, Mapping) else None
    if not isinstance(items, list) or not items:
        raise MalformedStateError("an F6 example names no damage")
    damages = [_damage(item, files) for item in items]
    if len({damage.file for damage in damages}) != len(damages):
        raise MalformedStateError("two damages on one file")
    return damages


def _stale_lock(lock: Path) -> None:
    """A lock file whose holder took the lock, wrote its process id and was killed: the kernel dropped the lock."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    holder = (
        "import fcntl, os, signal, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "os.write(fd, str(os.getpid()).encode())\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n"
    )
    ended = subprocess.run([sys.executable, "-c", holder, str(lock)], check=False, timeout=GIT_SECONDS)
    if ended.returncode != -9:
        raise RuntimeError(f"the lock holder ended with {ended.returncode}, not killed")


def damage_tree(scratch_root: Path, root: Path, damage: Damage) -> None:
    """Apply ``damage`` to the copy at ``root``, its path resolved against ``scratch_root`` before anything
    changes."""
    target = resolve_in_scratch(scratch_root, root / damage.file)
    if damage.kind is DamageKind.stale_lock:
        _stale_lock(target)
    elif damage.kind is DamageKind.half_written_temporary:
        temporary = resolve_in_scratch(
            scratch_root, target.with_name(f".{target.name}.{damage.offset:016x}.tmp")
        )
        written = target.read_bytes()
        temporary.write_bytes(written[: max(len(written) // 2, 1)])
    elif damage.kind is DamageKind.truncate:
        os.truncate(target, damage.offset % max(target.stat().st_size, 1))
    elif damage.kind is DamageKind.unreadable:
        target.chmod(0)
    elif damage.kind is DamageKind.empty:
        target.write_bytes(b"")
    else:
        target.unlink()
        target.mkdir()


def stage_sealed_manifest(scratch_root: Path, root: Path) -> str:
    """Stage the sealed manifest.json of ``STAMP_VERSION`` in the copy, which verify hashes to bind the stamp's
    version digest, and return its sha256."""
    target = resolve_in_scratch(scratch_root, root / SEALED_MANIFEST)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(SEALED_MANIFEST_BYTES)
    git(root, "add", SEALED_MANIFEST)
    # The tree objects and the index's tree cache that the recheck tools' own write-tree would add: a refused call
    # must leave .git as it found it (O5).
    git(root, "write-tree")
    return hashlib.sha256(SEALED_MANIFEST_BYTES).hexdigest()


def _stage_gate_decision(root: Path, evidence_sha256: str) -> None:
    """Stage ``STAMP_DECISION``: the approved ground gate decision of ``STAMP_VERSION`` with ``evidence_sha256``.
    Its transition leads to intent, not to the seed's stage, so ``recheck.stamp`` still finds no staged decision."""
    front = GateDecision.model_validate(
        {
            "id": STAMP_DECISION,
            "kind": "gate",
            "title": "The ground gate",
            "date": "2026-12-10",
            "status": "approved",
            "gate": "ground",
            "stage": "ground",
            "version": STAMP_VERSION,
            "transition": {"from": "ground", "to": "intent"},
            "evidence_sha256": evidence_sha256,
        }
    )
    save_decision(root, Decision(slug="ground-gate", front=front, body="Approved.\n"))
    git(root, "add", "design/decisions")


def _reformed(root: Path) -> EvidenceAssessment:
    """The assessment verify re-forms from the copy's index for ``STAMP_DECISION``, on today's date."""
    reader = RecheckGit(root)
    snapshot = reader.capture_staged("design", sealed_folders=SEALED_ROOTS)
    if isinstance(snapshot, GitRefusal):
        raise RuntimeError(f"the seed copy can't be captured: {snapshot.code}")
    blobs = read_pinned_blobs(reader, snapshot.files, snapshot.sealed_files)
    if isinstance(blobs, Finding):
        raise RuntimeError(f"the seed copy's blobs can't be read: {blobs.code}: {blobs.message}")
    formed = reformed_assessment(blobs, STAMP_DECISION, pinned_assessment, date.today())
    if formed is None:
        raise RuntimeError("the seed copy's evidence assessment can't be formed")
    return formed[0]


def plant_stamp(scratch_root: Path, root: Path) -> None:
    """Write a recheck stamp that is current for the copy's staged record, so verify passes on it: its manifest is
    the index's design/ files, each by its blob id and the sha256 of its bytes, and its version digest is that of
    the sealed manifest.json it stages. Verify re-forms the assessment, so the copy gets ``STAMP_DECISION``, which
    approves the assessment of ``STAMP_VERSION`` by its digest, and the stamp records that assessment."""
    version_sha256 = stage_sealed_manifest(scratch_root, root)
    _stage_gate_decision(root, "0" * 64)
    assessment = _reformed(root)
    # On this seed the assessment is the same whatever digest the decision records, so restaging the decision
    # with it keeps the assessment; were that ever not so, an undamaged verify would fail as stale.
    _stage_gate_decision(root, assessment_sha256(assessment))
    git(root, "write-tree")  # the tree objects the recheck tools' own write-tree would add (O5)
    manifest = {}
    for line in git(root, "ls-files", "-s", "-z", "--", "design").split("\0"):
        if line:
            fields, path = line.split("\t", 1)
            file_sha256 = hashlib.sha256((root / path).read_bytes()).hexdigest()
            manifest[path] = {"blob": fields.split()[1], "sha256": file_sha256}
    stage = parse_yaml((root / "design/product.yaml").read_text(encoding="utf-8"))["flow"]["stage"]
    stamp = RecheckStamp.model_validate(
        {
            "stage": stage,
            "gate": "ground",
            "decision": STAMP_DECISION,
            "transition": {"from": "ground", "to": "intent"},
            "version": STAMP_VERSION,
            "manifest_sha256": version_sha256,
            "manifest": manifest,
            "expected_sha256": assessment.expected_sha256,
            "assessment_sha256": assessment_sha256(assessment),
        }
    )
    target = resolve_in_scratch(scratch_root, root / STAMP_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(stamp.model_dump(mode="json", by_alias=True, exclude_none=True)), encoding="utf-8"
    )


@dataclass(frozen=True)
class TreeDamage:
    """F6's preparation: a fresh copy of ``seed`` with a current stamp and the example's damages, on ``files``."""

    seed: Path
    scratch_root: Path
    files: tuple[str, ...]
    _template: list[Path] = field(default_factory=list, init=False, repr=False, compare=False)

    def _stamped_seed(self) -> Path:
        """The seed with its current stamp planted, made on this instance's first use: the stamp is the same for every
        example, and forming it costs about a second (a git index capture and an assessment). An instance reads its
        seed once, so a new instance sees an edited seed."""
        if not self._template:
            template = Path(tempfile.mkdtemp(prefix="stamped-seed-", dir=self.scratch_root))
            fresh_copy(self.scratch_root, self.seed, template)
            plant_stamp(self.scratch_root, template)
            self._template.append(template)
        return self._template[0]

    def prepare(self, root: Path, value: Any) -> Prepared:
        damages = parse_damages(value, self.files)
        fresh_copy(self.scratch_root, self._stamped_seed(), root)
        for damage in damages:
            damage_tree(self.scratch_root, root, damage)
        kept = tuple(damage.file for damage in damages if damage.kind in CONTENT_DAMAGES)
        return Prepared(kept, pass_is_wrong=any(file in READ_FILES for file in kept))


def drawable_content_damages() -> frozenset[DamageKind]:
    """The content damages that exist on this machine. `unreadable` is `chmod 000`, which root reads through, so a run
    as root (the self-hosted pool) draws the others only."""
    if os.geteuid() == 0:
        return CONTENT_DAMAGES - {DamageKind.unreadable}
    return CONTENT_DAMAGES


def damage_combinations(families: Iterable[str], files: Iterable[str]) -> st.SearchStrategy[Any]:
    """F6's random combinations: one family, and one to six damages, each on its own file. A damage is drawn only
    where it reaches what the recheck tools read, as the matrix does: a content damage to the stamp, a temporary
    file beside a record file under ``design/``, or a stale lock. A draw of damage that reaches nothing would
    pass without anything observed."""
    record_files = sorted(file for file in files if file != STAMP_FILE)
    offset = st.integers(0, OFFSET_LIMIT)
    damage = st.one_of(
        st.fixed_dictionaries(
            {
                "kind": st.sampled_from(sorted(drawable_content_damages())),
                "file": st.just(STAMP_FILE),
                "offset": offset,
            }
        ),
        st.fixed_dictionaries(
            {
                "kind": st.just(DamageKind.half_written_temporary),
                "file": st.sampled_from(record_files),
                "offset": offset,
            }
        ),
        st.fixed_dictionaries(
            {"kind": st.just(DamageKind.stale_lock), "file": st.just(LOCK_FILE), "offset": offset}
        ),
    )
    return st.fixed_dictionaries(
        {
            "family": st.sampled_from(sorted(families)),
            "damages": st.lists(
                damage,
                min_size=1,
                max_size=len(DamageKind),
                unique_by=lambda item: item["file"],
            ),
        }
    )


# F7 git states


def cleared_environment(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """``environ`` without any ``GIT_*`` variable, so no inherited ``GIT_DIR`` or ``GIT_WORK_TREE`` points git
    elsewhere."""
    return {key: value for key, value in environ.items() if not key.startswith("GIT_")}


def git_environment(root: Path, environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The harness's git environment for the copy at ``root``: ``GIT_*`` cleared, discovery stopped at the copy's
    parent, and fixed commit dates."""
    return {
        **cleared_environment(environ),
        "GIT_CEILING_DIRECTORIES": str(root.resolve().parent),
        "GIT_AUTHOR_DATE": GIT_DATE,
        "GIT_COMMITTER_DATE": GIT_DATE,
    }


def git(root: Path, *args: str, fails: bool = False) -> str:
    """Run git in the copy at ``root`` with the harness's environment, bounded by ``GIT_SECONDS``; it must succeed,
    or fail when ``fails``. Its output."""
    ended = subprocess.run(
        ["git", *GIT_IDENTITY, "-C", str(root), *args],
        env=git_environment(root),
        capture_output=True,
        check=False,
        timeout=GIT_SECONDS,
    )
    if (ended.returncode != 0) != fails:
        detail = ended.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"git {' '.join(args)} ended with {ended.returncode} in {root}: {detail}")
    return ended.stdout.decode("utf-8", "replace").strip()


def discovers_repository(root: Path, environment: Mapping[str, str]) -> str | None:
    """The git folder that git's discovery finds from ``root`` under ``environment``, None when it finds none."""
    found = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--absolute-git-dir"],
        env=dict(environment),
        capture_output=True,
        check=False,
        timeout=GIT_SECONDS,
    )
    return found.stdout.decode("utf-8", "replace").strip() if found.returncode == 0 else None


def _conflict(root: Path, file: str) -> None:
    """Two branches that change ``file`` apart, with the copy on the first."""
    target = root / file
    original = target.read_bytes()
    git(root, "checkout", "-q", "-b", "fuzz-other")
    target.write_bytes(original + b"# fuzz-other\n")
    git(root, "commit", "-q", "-a", "-m", "other")
    git(root, "checkout", "-q", "-")
    target.write_bytes(original + b"# fuzz-main\n")
    git(root, "commit", "-q", "-a", "-m", "main")


def _shallow_clone(scratch_root: Path, root: Path, file: str) -> None:
    """A depth-1 clone at ``root`` of a two-commit source beside it."""
    source = resolve_in_scratch(scratch_root, root.with_name(f"{root.name}-shallow-source"))
    if source.exists():
        shutil.rmtree(source)
    target = root / file
    target.write_bytes(target.read_bytes() + b"# fuzz-second\n")
    git(root, "commit", "-q", "-a", "-m", "second")
    resolve_in_scratch(scratch_root, root).rename(source)
    git(source, "clone", "-q", "--depth", "1", source.as_uri(), str(root))


def _no_repository(scratch_root: Path, root: Path) -> None:
    """Remove the copy's ``.git``; refuse when a tool's own discovery would still find an enclosing repository."""
    shutil.rmtree(resolve_in_scratch(scratch_root, root / GIT_FOLDER))
    bounded = discovers_repository(root, git_environment(root))
    if bounded is not None:
        raise RuntimeError(f"the harness's discovery found {bounded} from the no-repository copy {root}")
    enclosing = discovers_repository(root, cleared_environment())
    if enclosing is not None:
        raise EnclosingRepositoryError(
            f"the no-repository copy {root} sits under the repository {enclosing}: a tool's own git discovery "
            "would find it, so the tool isn't run"
        )


def build_git_state(scratch_root: Path, root: Path, state: GitState, file: str) -> None:
    """Bring the fresh copy at ``root``, with its own ``.git``, into ``state``; conflicts are on ``file``."""
    if state in (GitState.mid_merge, GitState.mid_rebase):
        _conflict(root, file)
        git(root, "merge" if state is GitState.mid_merge else "rebase", "fuzz-other", fails=True)
    elif state is GitState.detached_head:
        git(root, "checkout", "-q", "--detach")
    elif state is GitState.stale_index_lock:
        resolve_in_scratch(scratch_root, root / GIT_FOLDER / "index.lock").write_bytes(b"")
    elif state is GitState.shallow_clone:
        _shallow_clone(scratch_root, root, file)
    elif state is GitState.untracked_design:
        shutil.rmtree(resolve_in_scratch(scratch_root, root / GIT_FOLDER))
        git(root, "init", "-q")
        git(root, "commit", "-q", "--allow-empty", "-m", "base")
    elif state is GitState.no_repository:
        _no_repository(scratch_root, root)
    problem = _state_problem(root, state)
    if problem is not None:
        raise RuntimeError(f"the copy at {root} isn't in the git state {state.value}: {problem}")


def _state_problem(root: Path, state: GitState) -> str | None:
    """What git itself reports that the copy at ``root`` isn't in ``state``, None when it is. The state of a
    failed ``git merge`` or ``git rebase`` is never taken from its exit code alone."""
    git_folder = root / GIT_FOLDER
    reached: dict[GitState, Callable[[], bool]] = {
        GitState.mid_merge: lambda: (git_folder / "MERGE_HEAD").is_file(),
        GitState.mid_rebase: lambda: (git_folder / "rebase-merge").is_dir(),
        GitState.detached_head: lambda: git(root, "symbolic-ref", "-q", "HEAD", fails=True) == "",
        GitState.stale_index_lock: lambda: (git_folder / "index.lock").is_file(),
        GitState.shallow_clone: lambda: git(root, "rev-parse", "--is-shallow-repository") == "true",
        GitState.untracked_design: lambda: (
            git(root, "ls-files", "--", "design") == "" and (root / "design").is_dir()
        ),
        GitState.no_repository: lambda: discovers_repository(root, git_environment(root)) is None,
    }
    return None if reached[state]() else "git doesn't report it"


@dataclass(frozen=True)
class GitStates:
    """F7's preparation: a fresh copy of ``seed``, with its own ``.git``, in the example's git state."""

    seed: Path
    scratch_root: Path
    file: str
    """The record file both branches of a conflict change."""

    def prepare(self, root: Path, value: Any) -> Prepared:
        state = value.get("state") if isinstance(value, Mapping) else None
        if not isinstance(state, str) or state not in GitState.__members__:
            raise MalformedStateError(f"no git state in {value!r}")
        fresh_copy(self.scratch_root, self.seed, root)
        build_git_state(self.scratch_root, root, GitState(state), self.file)
        return Prepared((GIT_FOLDER,), pass_is_wrong=GitState(state) not in READABLE_GIT_STATES)


# The cell


def never_passes(envelope: Mapping[str, Any] | None, prepared: Prepared) -> OracleResult:
    """O4: over a state whose record isn't whole, no ``ok`` result reports a passing verdict: the envelope's
    public ``verdict``, which is ``pass`` for a payload status of ``pass`` and of ``not_required`` alike, or a
    payload status that is either."""
    if envelope is None:
        return OracleResult(OracleId.O4, Outcome.incomplete, "no envelope")
    payload = envelope.get("payload")
    status = payload.get("status") if isinstance(payload, Mapping) else None
    passing = envelope.get("verdict") == "pass" or status in ("pass", "not_required")
    if prepared.pass_is_wrong and envelope.get("status") == "ok" and passing:
        return OracleResult(
            OracleId.O4, Outcome.failed, "a passing verdict over a broken record", severity="P0"
        )
    return OracleResult(OracleId.O4, Outcome.passed)


@dataclass(frozen=True)
class ExpectedOutcome:
    """The literal result a call must give: the envelope's status, the codes of its findings in order, its public
    verdict, and the path of its first finding when it names one. ``environment_prefix`` names findings the host's
    environment decides (``doctor.`` for ``env.doctor``, one for each check that isn't ``pass`` or ``skip``): those
    are left out of ``codes`` and judged by ``environment_problem`` instead."""

    status: str
    codes: tuple[str, ...]
    verdict: str | None = None
    path: str | None = None
    environment_prefix: str | None = None


Expect = Callable[[Any, str, str], ExpectedOutcome]
"""The result a tool must give for an example: the example, the tool and its arguments as JSON text."""

_ENVIRONMENT_STATUSES = ("fail", "warn", "unknown")


def environment_problem(found: Sequence[Mapping[str, Any]], verdict: object, prefix: str) -> str | None:
    """How the findings the host's environment decides, those whose code starts with ``prefix``, break their rule,
    None when they don't. Which ones there are depends on the machine, so the rule is structural: each code is a
    registered ``<prefix><check>.<status>`` with a status that isn't ``pass`` or ``skip``; a failed required check is
    the one error, and the verdict is ``fail`` exactly when there is one, so a damage can't turn it to a pass over an
    error or a fail over none."""
    for item in found:
        code = str(item.get("code"))
        if code not in CODES or code.rsplit(".", 1)[-1] not in _ENVIRONMENT_STATUSES:
            return f"{code} is not a registered {prefix}<check>.<fail|warn|unknown> code"
    failed = any(item.get("severity") == "error" for item in found)
    if failed != (verdict == "fail"):
        return f"verdict {verdict} with{'' if failed else ' no'} error finding"
    return None


def outcome_problem(expected: ExpectedOutcome, envelope: Mapping[str, Any]) -> str | None:
    """How ``envelope`` differs from ``expected``, None when it doesn't."""
    findings = envelope.get("findings")
    found = [item for item in findings if isinstance(item, Mapping)] if isinstance(findings, list) else []
    prefix = expected.environment_prefix
    environment = [item for item in found if prefix and str(item.get("code")).startswith(prefix)]
    found = [item for item in found if item not in environment]
    if prefix and (problem := environment_problem(environment, envelope.get("verdict"), prefix)):
        return problem
    codes = tuple(str(item.get("code")) for item in found)
    path = found[0].get("path") if found else None
    verdict = None if prefix else envelope.get("verdict")
    got = (envelope.get("status"), codes, verdict, path if expected.path else None)
    if got != (expected.status, expected.codes, expected.verdict, expected.path):
        return f"expected {expected}, got status {got[0]}, codes {list(codes)}, verdict {got[2]}, path {path}"
    return None


def left_alone(before: Mapping[str, str], after: Mapping[str, str], kept: Collection[str]) -> OracleResult:
    """O5's data-loss half: the call changed nothing under a path it must leave alone, whatever it answered."""
    changed = sorted(
        path
        for path in changed_paths(before, after)
        if any(path == name or path.startswith(f"{name}/") for name in kept)
    )
    if changed:
        detail = f"the call changed {', '.join(changed[:5])}, which it must leave alone"
        return OracleResult(OracleId.O5, Outcome.failed, detail, severity="P0")
    return OracleResult(OracleId.O5, Outcome.passed)


def _unobserved(detail: str) -> Judged:
    return Judged({oracle: OracleResult(oracle, Outcome.incomplete, detail) for oracle in OracleId})


def _merged(judged: list[Judged]) -> Judged:
    """One example over several tools: each oracle's worst result, and the first tool's failure."""
    results = {
        oracle: worst(*(item.results[oracle] for item in judged if oracle in item.results))
        for oracle in OracleId
        if any(oracle in item.results for item in judged)
    }
    failing = next((item for item in judged if item.failure is not None), None)
    if failing is None:
        return Judged(results)
    return Judged(results, failing.failure, failing.detail)


@dataclass(frozen=True)
class TreeStateCell:
    """One F6 or F7 cell: each example names a tool family, whose runnable tools each run with their seed
    arguments, and with each of their ``more_arguments``, on a fresh copy in the example's state. Each call is
    bounded by its limit or what is left of the target's cap."""

    case_id: str
    target: str
    family_tools: Mapping[str, tuple[str, ...]]
    arguments: Mapping[str, str]
    """Each tool's seed arguments, as JSON text."""
    limits: Mapping[str, CallLimit]
    caller: Caller
    copies: ProjectCopies
    prepare: Prepare
    expect: Expect
    volatile: Mapping[str, Collection[str]]
    deadline: Deadline | None = None
    more_arguments: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """Further arguments, as JSON text, that a tool is also called with."""

    def check(self, value: Any, index: int) -> Judged:
        family = value.get("family") if isinstance(value, Mapping) else None
        tools = self.family_tools.get(family) if isinstance(family, str) else None
        if not tools:
            return _unobserved(f"no runnable tool family in {value!r}")
        calls = [
            (tool, arguments)
            for tool in tools
            for arguments in (self.arguments[tool], *self.more_arguments.get(tool, ()))
        ]
        try:
            return _merged([self._judge(tool, arguments, value, index) for tool, arguments in calls])
        except MalformedStateError as error:
            return _unobserved(str(error))

    def _seconds(self, limit: CallLimit) -> float:
        return limit.seconds if self.deadline is None else self.deadline.bound(limit.seconds)

    def _intended(
        self, value: Any, tool: str, arguments: str, envelope: Mapping[str, Any] | None
    ) -> OracleResult:
        if envelope is None:
            return OracleResult(OracleId.O4, Outcome.incomplete, "no envelope")
        problem = outcome_problem(self.expect(value, tool, arguments), envelope)
        if problem is not None:
            return OracleResult(OracleId.O4, Outcome.failed, problem)
        return OracleResult(OracleId.O4, Outcome.passed)

    def _judge(self, tool: str, arguments: str, value: Any, index: int) -> Judged:
        sampled = index % O6_SAMPLE_EVERY == 0
        prepared = self.prepare(self.copies.work, value)
        if sampled:
            self.prepare(self.copies.twin, value)
        limit = self.limits[tool]
        before = tree_snapshot(self.copies.work)
        run, envelope = self.caller.call_envelope(self.copies.work, tool, arguments, self._seconds(limit))
        after = tree_snapshot(self.copies.work)
        runs, envelopes = [run], [envelope]
        if sampled:
            second_run, second = self.caller.call_envelope(
                self.copies.twin, tool, arguments, self._seconds(limit)
            )
            runs.append(second_run)
            envelopes.append(second)
        results = call_results(runs, envelopes, tool, limit)
        results[OracleId.O4] = worst(
            never_passes(envelope, prepared), self._intended(value, tool, arguments, envelope)
        )
        results[OracleId.O5] = worst(
            left_alone(before, after, prepared.kept),
            refusal_leaves_no_trace(envelope, TreeChange(before, after)),
        )
        if sampled:
            results[OracleId.O6] = deterministic(envelope, envelopes[1], self.volatile.get(tool, ()))
        results[OracleId.O7] = self.copies.sentinel.judge(runs)
        return first_failure(results, CaseSite(self.case_id, self.target, tool), run, first_code(envelope))
