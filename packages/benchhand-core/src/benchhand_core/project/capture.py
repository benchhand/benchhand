# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Capture: the project's source as blobs, each read once and checked against a second stat (design-v8.7 §§1, 5 Capture;
bead bhn-gp6tx.4).

- **The path set** is the union of the source paths under the current ``benchhand.toml`` and under the one in
  ``<W>/head``'s tree H, over the files on disk and the paths of H's tree (RI-1). A path of the set that holds no
  file now is recorded as absent, so H's source that was deleted since leaves the next tree.
- **Source** is the authored files of §1's tree, the *named paths*: the project files, ``decisions/DR-*.md``,
  ``assembly/*.toml``, each part's ``part.toml``, ``model.py`` or STEP, the rule lists and the ``[build.inputs]``
  files. *Glob matches* add ``lib/**``, ``assets/**`` and the ``[source] extra`` globs. ``.benchhand/``,
  ``exports/``, a nested ``.git`` and OS or editor junk (:func:`~benchhand_core.record.ignore.is_junk`) are never
  source.
- **Ignore rules [INV-10].** A named path is captured whatever the repository's ignore rules say, and each one a
  rule hides is a ``save.source_ignored`` warning. A glob match that a rule hides is left out. libgit2 answers
  (``Repository.path_is_ignored``), so no system git runs.
- **A second stat.** Each file is written to the object database once, with its (device, inode, size, mtime, mode) taken
  before and after. A file whose stat moved is read again, up to three more times, and then the capture stops with
  ``save.files_changing``. A link is captured as git keeps one, its target; anything else that isn't a regular file
  counts as absent. Nothing is parsed: a file that isn't valid TOML is captured as it is.

A ``benchhand.toml`` that can't be read or parsed, here or in H, adds no globs or inputs, so the capture goes on
with the named paths and the other config's."""

from __future__ import annotations

import contextlib
import os
import stat
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BuildSettings, SourceSettings
from pygit2.enums import FileMode

from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.ignore import is_junk
from benchhand_core.storage.inside import read_regular

__all__ = [
    "FILES_CHANGING",
    "RESTAGES",
    "SOURCE_IGNORED",
    "Captured",
    "CapturedFile",
    "SourceRules",
    "capture",
    "source_rules",
]

FILES_CHANGING = "save.files_changing"
SOURCE_IGNORED = "save.source_ignored"
RESTAGES = 3  # reads of a file after the first whose stat moved, before save.files_changing

_NAMED_FILES = (
    CONFIG_FILE,
    "flow.toml",
    "spec.md",
    "requirements.toml",
    "assembly.toml",
    "materials.toml",
    "interfaces.toml",
    "machines.toml",
)
_NAMED_GLOBS = (
    "decisions/DR-*.md",
    "assembly/*.toml",
    "parts/*/part.toml",
    "parts/*/model.py",
    "parts/*/*.step",
    "rules/*.cel.toml",
    "rules/*.celbundle.json",
)
_SOURCE_GLOBS = ("lib/**", "assets/**")
_NOT_SOURCE = frozenset({".benchhand", "exports"})  # first segments: local state and release zips (§1)
_GIT = ".git"


@dataclass(frozen=True)
class SourceRules:
    """What one ``benchhand.toml`` makes source: the named paths, with its ``[build.inputs]`` files, and the glob
    matches, with its ``[source] extra`` globs. Paths are relative to the project folder, with ``/``."""

    extra: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()

    def named(self, path: str) -> bool:
        """Whether ``path`` is a named path: captured whatever the ignore rules say."""
        if _excluded(path):
            return False
        return (
            path in _NAMED_FILES or path in self.inputs or any(_matches(glob, path) for glob in _NAMED_GLOBS)
        )

    def glob_matched(self, path: str) -> bool:
        """Whether ``path`` is a glob match: captured unless an ignore rule hides it."""
        if _excluded(path):
            return False
        return any(_matches(glob, path) for glob in (*_SOURCE_GLOBS, *self.extra))

    def may_hold_named(self, folder: str) -> bool:
        """Whether a named path can lie below the folder ``folder``, so a walk enters it though a rule ignores it."""
        parts = folder.split("/")
        patterns = (*_NAMED_GLOBS, *self.inputs)
        return any(_may_match_below(pattern.split("/"), parts) for pattern in patterns)


def source_rules(data: bytes | None) -> SourceRules:
    """The :class:`SourceRules` of a ``benchhand.toml`` holding ``data``. No file, bytes that aren't TOML, and a
    ``[source]`` or ``[build]`` table its contract refuses each add nothing; an input or glob with a ``.`` or
    ``..`` segment names nothing in the project and is dropped."""
    if data is None or len(data) > TOML_CAP_BYTES:
        return SourceRules()
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return SourceRules()
    extra = _table(SourceSettings, document.get("source")).extra or []
    inputs = _table(BuildSettings, document.get("build")).inputs or {}
    return SourceRules(
        tuple(glob for glob in extra if _relative(glob)),
        tuple(path for path in inputs.values() if _relative(path)),
    )


def _table[T: pydantic.BaseModel](model: type[T], value: object) -> T:
    try:
        return model.model_validate(value if isinstance(value, Mapping) else {})
    except pydantic.ValidationError:
        return model.model_validate({})


def _relative(path: str) -> bool:
    return not path.startswith("/") and all(part not in ("", ".", "..") for part in path.split("/"))


@dataclass(frozen=True)
class CapturedFile:
    """One captured file: its blob and its git file mode."""

    oid: pygit2.Oid
    mode: FileMode


@dataclass(frozen=True)
class Captured:
    """A capture: each path of the set, relative to the worktree root, with its file, or None when it is absent;
    and a ``save.source_ignored`` warning for each named path a rule hides."""

    files: Mapping[str, CapturedFile | None]
    findings: tuple[Finding, ...] = ()

    def blobs(self) -> list[pygit2.Oid]:
        """The blob of each captured file."""
        return [file.oid for file in self.files.values() if file is not None]


class _Changing(Exception):
    def __init__(self, path: str) -> None:
        self.path = path


def capture(
    repo: pygit2.Repository, folder: Path, project_path: str, head: pygit2.Tree | None
) -> Captured | Finding:
    """Capture the source of the project in ``folder``, which lies at ``project_path`` in the worktree of ``repo``,
    against H's tree ``head`` (None when ``<W>/head`` is absent). A file whose stat moves on every read gives
    ``save.files_changing`` naming it. The caller holds the project lock."""
    prefix = "" if project_path == "." else f"{project_path}/"
    rules = (_current_rules(folder), _head_rules(head, prefix))
    named, matched = _on_disk(repo, folder, prefix, rules)
    paths = named | matched | _in_head(head, prefix, rules)
    files: dict[str, CapturedFile | None] = {}
    try:
        for path in sorted(paths):
            files[prefix + path] = _capture_file(repo, folder, path)
    except _Changing as changing:
        return _changing(changing.path)
    ignored = [path for path in sorted(named) if files[prefix + path] and repo.path_is_ignored(prefix + path)]
    return Captured(files, tuple(_ignored(path) for path in ignored))


def _current_rules(folder: Path) -> SourceRules:
    try:
        return source_rules(read_regular(folder / CONFIG_FILE, TOML_CAP_BYTES))
    except OSError:
        return SourceRules()


def _head_rules(head: pygit2.Tree | None, prefix: str) -> SourceRules:
    if head is None:
        return SourceRules()
    with contextlib.suppress(KeyError):
        entry = head[prefix + CONFIG_FILE]
        if isinstance(entry, pygit2.Blob) and entry.size <= TOML_CAP_BYTES:
            return source_rules(entry.data)
    return SourceRules()


def _in_head(head: pygit2.Tree | None, prefix: str, rules: tuple[SourceRules, ...]) -> set[str]:
    """The paths of H's tree under the project folder that either config makes source."""
    if head is None:
        return set()
    subtree: object = head
    if prefix:
        try:
            subtree = head[prefix.rstrip("/")]
        except KeyError:
            return set()
    if not isinstance(subtree, pygit2.Tree):
        return set()
    return {
        path for path in _tree_paths(subtree, "") if any(r.named(path) or r.glob_matched(path) for r in rules)
    }


def _tree_paths(tree: pygit2.Tree, base: str) -> Iterator[str]:
    for entry in tree:
        path = f"{base}{entry.name}"
        if isinstance(entry, pygit2.Tree):
            yield from _tree_paths(entry, f"{path}/")
        else:
            yield path


def _on_disk(
    repo: pygit2.Repository, folder: Path, prefix: str, rules: tuple[SourceRules, ...]
) -> tuple[set[str], set[str]]:
    """The files below ``folder`` that either config names, and the glob matches no ignore rule hides."""
    named: set[str] = set()
    matched: set[str] = set()
    for path in _walk(repo, folder, prefix, rules):
        if any(r.named(path) for r in rules):
            named.add(path)
        elif any(r.glob_matched(path) for r in rules) and not repo.path_is_ignored(prefix + path):
            matched.add(path)
    return named, matched


def _walk(
    repo: pygit2.Repository, folder: Path, prefix: str, rules: tuple[SourceRules, ...]
) -> Iterator[str]:
    """Each file and link below ``folder``, relative to it. A walk enters no linked folder, nested repository,
    folder that is never source, or ignored folder that can hold no named path."""
    for current, folders, names in os.walk(folder):
        base = Path(current).relative_to(folder).as_posix()
        base = "" if base == "." else f"{base}/"
        folders[:] = [name for name in folders if _enters(repo, folder, prefix, f"{base}{name}", rules)]
        yield from (f"{base}{name}" for name in names)


def _enters(
    repo: pygit2.Repository, folder: Path, prefix: str, path: str, rules: tuple[SourceRules, ...]
) -> bool:
    if _excluded(path) or os.path.lexists(folder / path / _GIT):
        return False
    return not repo.path_is_ignored(f"{prefix}{path}/") or any(r.may_hold_named(path) for r in rules)


def _excluded(path: str) -> bool:
    parts = path.split("/")
    return parts[0] in _NOT_SOURCE or _GIT in parts or is_junk(PurePosixPath(path))


def _matches(pattern: str, path: str) -> bool:
    """Whether ``path`` matches the glob ``pattern``, segment by segment: ``*`` and ``?`` within one segment, and a
    ``**`` segment over any number of them, at least one at the end (``lib/**`` holds what is in ``lib/``).
    Python 3.12 has no ``PurePath.full_match``."""
    return _match_parts(pattern.split("/"), path.split("/"))


def _match_parts(pattern: list[str], parts: list[str]) -> bool:
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        start = 0 if rest else 1
        return any(_match_parts(rest, parts[index:]) for index in range(start, len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], head) and _match_parts(rest, parts[1:])


def _may_match_below(pattern: list[str], folder: list[str]) -> bool:
    """Whether a path below the folder ``folder`` can match ``pattern``."""
    for index, part in enumerate(folder):
        if index >= len(pattern) - 1:
            return pattern[min(index, len(pattern) - 1)] == "**"
        if pattern[index] == "**":
            return True
        if not fnmatchcase(part, pattern[index]):
            return False
    return True


def _blob_of(repo: pygit2.Repository, path: Path) -> pygit2.Oid:
    """Write the regular file ``path``'s bytes to the object database as they are, with no filter."""
    return repo.create_blob_fromdisk(str(path))


def _capture_file(repo: pygit2.Repository, folder: Path, path: str) -> CapturedFile | None:
    """The file at ``path`` below ``folder``, read once and stat again, or None when no file or link is there."""
    full = folder / path
    for _ in range(1 + RESTAGES):
        try:
            before = os.lstat(full)
            captured = _read(repo, full, before.st_mode)
            after = os.lstat(full)
        except (OSError, pygit2.GitError) as failed:
            if not os.path.lexists(full):
                return None
            if not isinstance(failed, FileNotFoundError):
                raise
            continue  # replaced while it was read
        if _stamp(before) == _stamp(after):
            return captured
    raise _Changing(path)


def _read(repo: pygit2.Repository, full: Path, mode: int) -> CapturedFile | None:
    if stat.S_ISLNK(mode):
        return CapturedFile(repo.create_blob(os.fsencode(os.readlink(full))), FileMode.LINK)
    if not stat.S_ISREG(mode):
        return None
    executable = mode & stat.S_IXUSR
    return CapturedFile(_blob_of(repo, full), FileMode.BLOB_EXECUTABLE if executable else FileMode.BLOB)


def _stamp(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_mode)


def _changing(path: str) -> Finding:
    message = (
        f"{path} changed each time it was read, {1 + RESTAGES} times, so nothing was captured; "
        "let the program writing it finish, then try again"
    )
    return Finding(code=FILES_CHANGING, severity=Severity.error, subject="source", path=path, message=message)


def _ignored(path: str) -> Finding:
    message = (
        f"{path} is source, so it is captured, though a git ignore rule hides it; "
        "git add leaves it out of a commit of your own until git add -f"
    )
    return Finding(
        code=SOURCE_IGNORED, severity=Severity.warning, subject="source", path=path, message=message
    )
