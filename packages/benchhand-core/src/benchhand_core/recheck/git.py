# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Git reads of recheck stamp and verify: one snapshot of the record folder, read by object id (spec 013,
FR-060, FR-061, FR-072, FR-073, FR-077, FR-079; research R11).

A ``RecheckGit`` is one stamp or verify call. Each Git call goes through ``env.probe.run_probe`` as an argument
list with no shell, as ``storage/git.py`` does, and all of them share the one ``RECHECK_DEADLINE_S``. A call
captures one snapshot, and then reads its files:

- *Staged*: HEAD, then the index as a tree (``git write-tree``, which adds tree objects and changes nothing
  else), then HEAD again. A second HEAD that differs from the first, as after a branch switch, is
  ``recheck.snapshot_moved``. The untracked files Git doesn't ignore under the record folder are listed too.
- *Committed*: HEAD's tree and HEAD's first parent, read from HEAD's raw header (``git cat-file commit``). An
  unborn HEAD has no tree, and the caller refuses it. A HEAD with no ``parent`` line is a root commit and has no
  baseline. A HEAD whose parent object isn't in the clone is a shallow boundary, so its baseline is unknown and
  the call is refused.

The record files are the files tracked under the record folder in that tree. A staged capture may also list the
files tracked under the sealed folders, in the same listing, so its files count towards the same bounds. A file is
read as a blob by its object id, so a later ``git add`` or a branch switch never changes it, and the working tree
is never read. The blob id is the one Git reports, in the repository's own hash algorithm (FR-079).

Bounds (``recheck.limits``) hold before any read: the listing and the stray-file scan end their Git child at
entry ``RECHECK_MAX_MANIFEST_ENTRIES + 1``, and by an output cap of bytes, the listed sizes are checked against
``RECHECK_MAX_FILE_BYTES`` and ``RECHECK_MAX_READ_BYTES``, and a blob is read with its output capped at its
listed size, or refused unread when it is past its caller's own bound, as a product record past
``record.yaml_max_bytes`` is. A blob of size 0 is empty with no Git call, once Git is known to be there and the deadline hasn't
passed. Past a bound or the deadline the probe runner ends the
Git child and the call gives ``recheck.read_limit``.

Git that can't be run gives ``recheck.git_unavailable``. Git that runs and can't give the snapshot, as for an
unmerged index or a HEAD that exists and doesn't resolve, gives ``recheck.snapshot_unavailable``. A refusal
carries a fixed message: it never quotes Git's output or an OS error's text.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.env.probe import (
    ProbeLimits,
    ProbeOutcome,
    ProbeResult,
    probe_environment,
    resolve_program,
    run_probe,
)
from benchhand_core.recheck import limits
from benchhand_core.record.evidence.paths import ClaimedRoot, ProbedEntry, claim_version_root

__all__ = [
    "GIT_UNAVAILABLE",
    "READ_LIMIT",
    "SNAPSHOT_MOVED",
    "SNAPSHOT_UNAVAILABLE",
    "GitRefusal",
    "RecheckGit",
    "Snapshot",
    "TrackedFile",
]

GIT_UNAVAILABLE = "recheck.git_unavailable"
SNAPSHOT_UNAVAILABLE = "recheck.snapshot_unavailable"
SNAPSHOT_MOVED = "recheck.snapshot_moved"
READ_LIMIT = "recheck.read_limit"

_SUBJECT = "recheck"
_SHORT_OUTPUT_BYTES = 4096
"""A commit id, a tree id or a ref name: one line of at most a path's length."""
_MAX_ENTRY_BYTES = 4096 + 128
"""A listing entry: a path of at most 4096 bytes (PATH_MAX) and Git's mode, type, id and size fields."""
_COMMIT_BYTES = 1024 * 1024
"""The most of a commit's raw text that is read. ``cat-file commit`` writes the message too, so the cap holds a
long squash message; only the header, up to the first blank line, is parsed. A larger commit is refused."""
_OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TREE_MODE = "040000"
_LINK_MODE = "120000"
_NO_REF = 1
"""``git rev-parse --verify -q`` ends with 1, and no output, for a name that isn't there."""


@dataclass(frozen=True)
class GitRefusal:
    """Why a Git read gave no answer: one of the four ``recheck.*`` codes of this module and a fixed message."""

    code: str
    message: str

    def finding(self) -> Finding:
        return Finding.model_validate(
            {"code": self.code, "severity": Severity.error, "subject": _SUBJECT, "message": self.message}
        )


class _Refused(Exception):
    """Carries a refusal out of the helpers to the public method that returns it."""

    def __init__(self, refusal: GitRefusal) -> None:
        super().__init__(refusal.code)
        self.refusal = refusal


@dataclass(frozen=True)
class TrackedFile:
    """A record file of a snapshot: its path below the project folder, the Git blob id, the listed size and the
    tree entry's mode (``100644`` for a regular file, ``120000`` for a symlink)."""

    path: str
    blob: str
    size: int
    mode: str = ""


@dataclass(frozen=True)
class Snapshot:
    """What one capture pinned. ``commit`` is HEAD, None on an unborn branch. ``baseline_commit`` is the commit
    FR-063's raise check reads: HEAD in staged mode, HEAD's first parent in committed mode; None when there is
    none. ``tree`` is the index tree (staged) or HEAD's tree (committed); it is None in committed mode on an
    unborn HEAD, where the caller refuses with ``recheck.no_target``. ``stray_files`` are the untracked,
    unignored files under the record folder, and only staged mode lists them. ``sealed_files`` are the files
    tracked under the sealed folders a staged capture was also asked to pin, listed with the record files, so the
    work bounds hold over both."""

    commit: str | None
    baseline_commit: str | None
    tree: str | None
    files: tuple[TrackedFile, ...]
    stray_files: tuple[str, ...]
    sealed_files: tuple[TrackedFile, ...] = ()


class RecheckGit:
    """The Git reads of one stamp or verify call in the project at ``root``. Its deadline starts here."""

    def __init__(self, root: Path, *, environ: Mapping[str, str] = os.environ) -> None:
        self._root = root
        # GIT_NO_LAZY_FETCH: in a partial clone a missing object stays missing, never fetched from the promisor
        # remote, so a presence check is local. Older Git ignores the variable.
        # GIT_ALLOW_PROTOCOL empty: no transport at all, so Git that predates GIT_NO_LAZY_FETCH can't fetch either.
        self._environment = {**probe_environment(environ), "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
        self._git = resolve_program("git", environ)
        self._deadline = time.monotonic() + limits.RECHECK_DEADLINE_S

    def capture_staged(
        self, record_folder: str, *, sealed_folders: tuple[str, ...] = ()
    ) -> Snapshot | GitRefusal:
        """Pin HEAD and the index tree, and list the record files and the stray files of ``record_folder``, a
        path below the project folder. With ``sealed_folders``, the files tracked under them are listed in the same
        listing, under the same bounds, and its stray files are not looked for."""
        try:
            head = self._head()
            tree = self._line(["write-tree"], "the index can't be written as a tree")
            if self._head() != head:
                raise _Refused(
                    GitRefusal(
                        SNAPSHOT_MOVED, "HEAD moved while the index was captured, so nothing was read."
                    )
                )
            files, sealed = self._partitioned(tree, record_folder, (record_folder, *sealed_folders))
            return Snapshot(head, head, tree, files, self._stray_files(record_folder), sealed)
        except _Refused as refused:
            return refused.refusal

    def capture_committed(self, record_folder: str) -> Snapshot | GitRefusal:
        """Pin HEAD's tree and list the record files of ``record_folder``. An unborn HEAD gives a snapshot with
        no tree and no files."""
        try:
            head = self._head()
            if head is None:
                return Snapshot(None, None, None, (), ())
            tree = self._line(["rev-parse", "--verify", f"{head}^{{tree}}"], "HEAD has no tree")
            baseline = self._baseline(head)
            return Snapshot(head, baseline, tree, self._tracked_files(tree, record_folder), ())
        except _Refused as refused:
            return refused.refusal

    def pinned_files(
        self, tree: str, record_folder: str, sealed_folders: tuple[str, ...]
    ) -> tuple[tuple[TrackedFile, ...], tuple[TrackedFile, ...]] | GitRefusal:
        """The files tracked under ``record_folder`` and under ``sealed_folders`` in the pinned ``tree``, listed in
        one listing under the same bounds, as a staged capture with sealed folders lists them. Verify lists the
        sealed files this way only once it re-forms an assessment."""
        try:
            return self._partitioned(tree, record_folder, (record_folder, *sealed_folders))
        except _Refused as refused:
            return refused.refusal

    def _partitioned(
        self, tree: str, record_folder: str, folders: tuple[str, ...]
    ) -> tuple[tuple[TrackedFile, ...], tuple[TrackedFile, ...]]:
        """One listing of ``folders`` in ``tree``, split into the files below ``record_folder`` and the rest."""
        listed = self._tracked_files(tree, *folders)
        files = tuple(file for file in listed if _below(file.path, record_folder))
        return files, tuple(file for file in listed if not _below(file.path, record_folder))

    def read(
        self, file: TrackedFile, *, max_bytes: int | None = None, bound: str = "RECHECK_MAX_FILE_BYTES"
    ) -> bytes | GitRefusal:
        """The bytes of ``file``'s blob. Its output is capped at the listed size; a blob of size 0 is empty with
        no Git call, but still needs Git to be there and the deadline to hold. With the caller's ``max_bytes``, a
        blob listed past it is ``recheck.read_limit`` naming ``bound``, and Git doesn't read it."""
        try:
            if max_bytes is not None and file.size > max_bytes:
                raise _read_limit(bound)
            self._time_left()
            if file.size == 0:
                return b""
            result = self._run(["cat-file", "blob", file.blob], file.size, "RECHECK_MAX_FILE_BYTES")
        except _Refused as refused:
            return refused.refusal
        if result.returncode != 0 or len(result.output) != file.size:
            return GitRefusal(SNAPSHOT_UNAVAILABLE, "A record file's blob can't be read from Git.")
        return result.output

    def file_at(self, commit: str, path: str) -> TrackedFile | None | GitRefusal:
        """The blob of the file ``path`` in ``commit``'s tree, or in the tree ``commit`` names, which is read with
        ``read``; None when that tree has no such file. Verify reads the baseline commit's product record, and the
        judged tree's sealed version manifest, this way."""
        try:
            files = self._tracked_files(commit, path)
        except _Refused as refused:
            return refused.refusal
        return next((file for file in files if file.path == path), None)

    def version_root(self, tree: str, version: str) -> ClaimedRoot | GitRefusal:
        """The sealed root `tree` holds built `version` under, chosen by the reader's rule (`claim_version_root`),
        each component probed by its entry mode, never followed: a symlink or a file on the `.benchhand/sealed/`
        path claims that root and refuses the version, so neither stamp nor verify falls back to hw/."""
        try:
            return claim_version_root(lambda path: self._probed(tree, path), version)
        except _Refused as refused:
            return refused.refusal

    def _probed(self, tree: str, path: str) -> ProbedEntry:
        mode = self._entry_mode(tree, path)
        if mode is None:
            return None
        return "folder" if mode == _TREE_MODE else "link" if mode == _LINK_MODE else "file"

    def _entry_mode(self, tree: str, path: str) -> str | None:
        """The mode of the entry `path` itself in `tree`, not listed below (``040000`` for a folder, ``120000``
        for a symlink), or None when `tree` has no such entry."""
        result = self._run(["ls-tree", "-z", tree, "--", path], _MAX_ENTRY_BYTES, "")
        if result.returncode != 0:
            raise _unresolved()
        for entry in self._entries(result):
            fields, _, listed = entry.partition(b"\t")
            if listed.decode("utf-8", "surrogateescape") == path:
                return fields.split()[0].decode("ascii")
        return None

    def _head(self) -> str | None:
        """HEAD as one commit id, None on an unborn branch. A ref that exists and doesn't resolve to a commit,
        and a detached HEAD that doesn't, are refused."""
        commit = self._run(["rev-parse", "--verify", "-q", "HEAD^{commit}"], _SHORT_OUTPUT_BYTES, "")
        if commit.returncode == 0:
            return self._text(commit)
        ref = self._run(["symbolic-ref", "-q", "HEAD"], _SHORT_OUTPUT_BYTES, "")
        if ref.returncode != 0:
            raise _unresolved()
        named = self._run(["rev-parse", "--verify", "-q", self._text(ref)], _SHORT_OUTPUT_BYTES, "")
        if named.returncode == _NO_REF and not named.output:
            return None
        raise _unresolved()

    def _baseline(self, head: str) -> str | None:
        """HEAD's first parent, None for a root commit. The parent is read from the commit's raw header, and must
        be an object in this clone: at a shallow boundary the header names a parent Git doesn't have."""
        raw = self._run(["cat-file", "commit", head], _COMMIT_BYTES, "")
        if raw.returncode != 0:
            raise _unresolved()
        header = raw.output.split(b"\n\n", 1)[0]
        parents = [line[len(b"parent ") :] for line in header.split(b"\n") if line.startswith(b"parent ")]
        if not parents:
            return None
        parent = parents[0].decode("ascii", "replace")
        if not _OBJECT_ID.fullmatch(parent):
            raise _unresolved()
        if self._run(["cat-file", "-e", parent], _SHORT_OUTPUT_BYTES, "").returncode != 0:
            raise _Refused(
                GitRefusal(
                    SNAPSHOT_UNAVAILABLE,
                    "Git can't give the snapshot: the baseline commit is not in this clone (shallow).",
                )
            )
        return parent

    def _tracked_files(self, tree: str, *folders: str) -> tuple[TrackedFile, ...]:
        cap = (limits.RECHECK_MAX_MANIFEST_ENTRIES + 1) * _MAX_ENTRY_BYTES
        result = self._run(
            ["ls-tree", "-r", "-l", "-z", tree, "--", *folders],
            cap,
            "RECHECK_MAX_MANIFEST_ENTRIES",
            limits.RECHECK_MAX_MANIFEST_ENTRIES + 1,
        )
        if result.returncode != 0:
            raise _unresolved()
        entries = self._entries(result)
        files = tuple(_tracked_file(entry) for entry in entries if _is_blob(entry))
        _check_sizes(files)
        return files

    def _stray_files(self, record_folder: str) -> tuple[str, ...]:
        cap = (limits.RECHECK_MAX_MANIFEST_ENTRIES + 1) * _MAX_ENTRY_BYTES
        result = self._run(
            ["ls-files", "-o", "--exclude-standard", "-z", "--", record_folder],
            cap,
            "RECHECK_MAX_MANIFEST_ENTRIES",
            limits.RECHECK_MAX_MANIFEST_ENTRIES + 1,
        )
        if result.returncode != 0:
            raise _unresolved()
        return tuple(entry.decode("utf-8", "surrogateescape") for entry in self._entries(result))

    @staticmethod
    def _entries(result: ProbeResult) -> list[bytes]:
        """The NUL-terminated entries of a listing, refused past ``RECHECK_MAX_MANIFEST_ENTRIES``."""
        entries = [entry for entry in result.output.split(b"\0") if entry]
        if len(entries) > limits.RECHECK_MAX_MANIFEST_ENTRIES:
            raise _read_limit("RECHECK_MAX_MANIFEST_ENTRIES")
        return entries

    def _line(self, args: Sequence[str], failure: str) -> str:
        result = self._run(args, _SHORT_OUTPUT_BYTES, "")
        text = self._text(result)
        if result.returncode != 0 or not text:
            raise _Refused(GitRefusal(SNAPSHOT_UNAVAILABLE, f"Git can't give the snapshot: {failure}."))
        return text

    @staticmethod
    def _text(result: ProbeResult) -> str:
        return result.output.decode("utf-8", "replace").strip()

    def _time_left(self) -> float:
        """The seconds left of the deadline. Git must be installed and the deadline must not have passed."""
        if self._git is None:
            raise _Refused(
                GitRefusal(GIT_UNAVAILABLE, "Git is not installed, so no record file can be read.")
            )
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise _read_limit("RECHECK_DEADLINE_S")
        return remaining

    def _run(
        self, args: Sequence[str], max_output_bytes: int, bound: str, max_entries: int | None = None
    ) -> ProbeResult:
        """One Git call within the deadline's time left. ``bound`` names what an output past the cap, or past
        ``max_entries`` NUL-terminated entries, broke; no name means the answer is one short line, and more
        than that is no answer."""
        remaining = self._time_left()
        # --no-replace-objects: a replacement ref added after the capture must not change the bytes behind a
        # captured object id.
        command = [self._git, "--no-replace-objects", "--literal-pathspecs", "-C", str(self._root), *args]
        try:
            limit = ProbeLimits(remaining, max_output_bytes, max_entries)
            result = run_probe(command, limit, self._environment)
        except (OSError, RuntimeError):  # RuntimeError: the output reader thread could not start
            raise _Refused(
                GitRefusal(GIT_UNAVAILABLE, "Git could not be run, so no record file can be read.")
            ) from None
        if result.outcome is ProbeOutcome.timeout:
            raise _read_limit("RECHECK_DEADLINE_S")
        if result.outcome is ProbeOutcome.output:
            raise _read_limit(bound) if bound else _unresolved()
        return result


def _unresolved() -> _Refused:
    return _Refused(
        GitRefusal(SNAPSHOT_UNAVAILABLE, "Git can't give the snapshot: HEAD or the index is unusable.")
    )


def _read_limit(bound: str) -> _Refused:
    return _Refused(GitRefusal(READ_LIMIT, f"The record is larger than the read limit {bound} allows."))


def _below(path: str, folder: str) -> bool:
    folder = folder.rstrip("/")
    return path == folder or path.startswith(f"{folder}/")


def _is_blob(entry: bytes) -> bool:
    return entry.split(b"\t", 1)[0].split()[1:2] == [b"blob"]


def _tracked_file(entry: bytes) -> TrackedFile:
    """A ``git ls-tree -r -l -z`` entry: ``<mode> blob <id> <size>`` and a tab before the path."""
    fields, _, path = entry.partition(b"\t")
    mode, _, blob, size = fields.split()
    if not size.isdigit():  # a blob a partial clone doesn't have is listed with size "-" or "BAD"
        raise _unresolved()
    return TrackedFile(
        path.decode("utf-8", "surrogateescape"), blob.decode("ascii"), int(size), mode.decode("ascii")
    )


def _check_sizes(files: tuple[TrackedFile, ...]) -> None:
    """The listed sizes against the file and the snapshot bound, before any file is read."""
    if any(file.size > limits.RECHECK_MAX_FILE_BYTES for file in files):
        raise _read_limit("RECHECK_MAX_FILE_BYTES")
    if sum(file.size for file in files) > limits.RECHECK_MAX_READ_BYTES:
        raise _read_limit("RECHECK_MAX_READ_BYTES")
