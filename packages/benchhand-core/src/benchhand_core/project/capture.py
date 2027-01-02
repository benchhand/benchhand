# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Capture: the project's source as blobs, a snapshot of files that coexisted on disk (design-v8.7 §§1, 5 Capture;
bead bhn-gp6tx.4).

- **The path set** is the union of the source paths under the current ``benchhand.toml`` and under the one in
  ``<W>/head``'s tree H, over the files on disk and the paths of H's tree (RI-1). A named save widens it
  (:class:`Widened`) with its ``.gitignore`` and with H0's tree, read as H's is. A path of the set that holds no
  file now is recorded as absent, so H's source that was deleted since leaves the next tree. A git link (a
  submodule) of either tree is never in the set, so a tree built on H0 keeps it. The current rules
  come from the very bytes of ``benchhand.toml`` that are staged, read once.
- **Source** is the authored files of §1's tree, the *named paths*: the project files, ``decisions/DR-*.md``,
  ``explorations/*/exploration.toml`` and ``round-*.toml``, ``assembly/*.toml``, each part's ``part.toml``,
  ``model.py`` or STEP, the model its ``part.toml`` declares below its folder (:func:`declared_models`), the rule
  lists and the ``[build.inputs]`` files, and each sketch a captured round names that the walk lists. *Glob
  matches* add ``lib/**``, ``assets/**``, ``docs/**`` (the project's documents, such as a print guide or its
  pictures; bead bhn-lnuka), ``explorations/**`` (its other files) and the ``[source] extra`` globs. A link at
  ``explorations`` or a folder of it is a named path too, whatever the globs
  and ignore rules say, so the save checks see it and never credit what it holds. ``.benchhand/``, ``exports/``,
  a nested ``.git`` and OS or editor junk (:func:`~benchhand_core.record.ignore.is_junk`) are never source.
- **Ignore rules [INV-10].** A named path is captured whatever the repository's ignore rules say, and each one a
  rule hides is a ``save.source_ignored`` warning. A glob match that a rule hides is left out, one H holds
  included: it is recorded as absent, unread. libgit2 answers (``Repository.path_is_ignored``), so no system git
  runs.
- **The spelling on disk.** A path of H that the walk didn't find is absent when the walk lists its folder, so a
  case-only rename on a case-insensitive volume leaves the listed spelling alone, not a copy under each. Only a path
  below a folder the walk didn't enter is read, and a link there is ``record.path_refused``. The config is the
  entry the project folder lists as ``benchhand.toml``; a spelling a case-insensitive volume would open as it is
  only a file of the walk, so the config is never drafted under two names.
- **Links are leaves.** The walk lists a link as a file whatever it points to (a file, a folder, nothing, or
  nothing until a folder appears), never enters it, and the capture keeps its target text as mode 120000. A path of
  H below a link, whatever the link points to, is read through the link's folder and so is ``record.path_refused``,
  never absent. The walk and every read go through one descriptor of the project folder.
- **Contained, bounded reads** (:mod:`~benchhand_core.project.source_read`). Each read opens the path folder by
  folder from the project folder with no link followed, and reads at most ``TOML_CAP_BYTES`` of a project file a
  loader reads and ``SOURCE_CAP_BYTES`` of other source; a file past its cap is ``record.too_large``. The glob
  matches together are bounded too, a named save's only: past ``GLOB_SOURCE_MAX_FILES`` files, counted as the walk
  lists them so it stops there, or ``GLOB_SOURCE_CAP_BYTES`` bytes, by their sizes before any is read, the save is
  ``save.source_too_large``. Each is then read only while it keeps the stamp its size was counted by, and the bytes
  read stay within the bound. A draft, a restore's plan, a read without a save and an inventory stay tolerant.
  Only a confirmed missing path is absent: a folder or file the operating system won't search or read is
  ``record.unreadable``, never a deletion.
- **A whole snapshot.** Each file is staged once, with its stamp (device, inode, size, mtime, ctime, mode) taken
  before and after its read. After the last one the attempt walks again and stats every staged path, and a path
  whose mtime or ctime is within a coarse clock's reach of the attempt's start is hashed again. Anything that moved
  starts the attempt over, up to three more times, and then the capture stops with ``save.files_changing``, before
  any ref is written. A link is captured as git keeps one, its target. Nothing is parsed: a file that isn't valid
  TOML is captured as it is.
- **Never absent for what exists.** A folder at a named path, and a FIFO, socket or device at any source path, is
  ``record.path_refused`` and nothing is captured: taken as absent, it would drop the file the last version holds
  there from the next one.
- **Read without a save** (:func:`project_files`, :func:`source_inventory`). A read of the live project runs this
  capture's walk, rules and reads with nothing written and no lock taken: :func:`project_files` the files a loader
  reads, and :func:`source_inventory` the sha256 of every source file, where it leaves out, and names, a file or a
  folder below the project folder that a capture would stop at, and stops at its bounds.

A ``benchhand.toml`` that can't be parsed or is a link, here or in H, adds no globs or inputs, so the capture goes
on with the named paths and the other config's."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import itertools
import os
import posixpath
import stat
import time
import tomllib
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BuildSettings, SourceSettings
from pygit2.enums import FileMode

from benchhand_core.project.entities import is_project_file
from benchhand_core.project.explorations import (
    EXPLORATIONS_DIR,
    SKETCHES_DIR,
    exploration_path,
    is_exploration_container,
    is_sketch_path,
    sketch_names,
)
from benchhand_core.project.read import TOML_CAP_BYTES
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.source_read import (
    Entry,
    LinkedFolder,
    Moved,
    NotAFile,
    Stamp,
    TooLarge,
    Unreadable,
    entries,
    kind_of,
    load,
    probe,
    project_root,
)
from benchhand_core.record.finding import error, warning
from benchhand_core.record.ignore import is_junk

__all__ = [
    "FILES_CHANGING",
    "GLOB_SOURCE_CAP_BYTES",
    "GLOB_SOURCE_MAX_FILES",
    "PROJECT_FILES_CAP",
    "RESTAGES",
    "SOURCE_CAP_BYTES",
    "SOURCE_IGNORED",
    "SOURCE_TOO_LARGE",
    "Captured",
    "CapturedFile",
    "InventoryBounds",
    "LeftOut",
    "ProjectFiles",
    "SourceInventory",
    "SourceRules",
    "Widened",
    "capture",
    "declared_model",
    "declared_models",
    "glob_matches",
    "linked_project_file",
    "project_files",
    "source_inventory",
    "source_rules",
]

FILES_CHANGING = "save.files_changing"
SOURCE_IGNORED = "save.source_ignored"
SOURCE_TOO_LARGE = "save.source_too_large"
RESTAGES = 3  # attempts after the first that saw something move, before save.files_changing
SOURCE_CAP_BYTES = 100 * 1024 * 1024
"""The most bytes of one source file that isn't a project file a loader reads, such as a STEP model: GitHub's
limit for one file, past which no push of a version would succeed."""
GLOB_SOURCE_CAP_BYTES = 1024 * 1024 * 1024
"""The most bytes of the glob matches (``lib/**``, ``assets/**``, ``explorations/**`` and
``[source] extra``) that one save captures together: ten of the files :data:`SOURCE_CAP_BYTES` allows, and the size
past which a repository is too large to push to most hosts. A read without a save has no such bound."""
GLOB_SOURCE_MAX_FILES = 10_000
"""The most glob matches one save captures together, each a blob in the version."""
PROJECT_FILES_CAP = 256 * 1024 * 1024
"""The most bytes of the project files a loader reads, all together: a save or a diff of the live project holds them
at once while they load."""
COARSE_NS = 2_000_000_000  # FAT keeps mtime to 2 s, the coarsest of the volumes a project may lie on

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
    "explorations/*/exploration.toml",
    "explorations/*/round-*.toml",
    "assembly/*.toml",
    "parts/*/part.toml",
    "parts/*/model.py",
    "parts/*/*.step",
    "rules/*.cel.toml",
    "rules/*.celbundle.json",
)
_TEXT_GLOBS = (
    "decisions/DR-*.md",
    "explorations/*/exploration.toml",
    "explorations/*/round-*.toml",
    "assembly/*.toml",
    "parts/*/part.toml",
    "rules/*.cel.toml",
)
_PARTS = "parts"
_PART_TOML = "part.toml"
_SOURCE_GLOBS = ("lib/**", "assets/**", "docs/**", "explorations/**")
_LATER_GLOBS = frozenset({"docs/**"})
"""The source globs a later benchhand added (bead bhn-lnuka): a version whose manifest lists no path one matches may
predate it, so :meth:`SourceRules.managed_then` credits it only when the manifest lists such a path."""
_NOT_SOURCE = frozenset({".benchhand", "exports"})  # first segments: local state and release zips (§1)
_GIT = ".git"
_SEARCH = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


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

    def managed_then(self, path: str, listed: Collection[str]) -> bool:
        """Whether a version saved under these rules, whose manifest lists ``listed``, made ``path`` source: a named
        path, or a glob match of a glob it used. A glob of :data:`_LATER_GLOBS` counts only when ``listed`` holds a
        path it matches, since a version saved before it never captured what it matches; one that held nothing there
        reads as older too, which keeps a file rather than removes it."""
        if self.named(path):
            return True
        if _excluded(path):
            return False
        used = (
            glob
            for glob in _SOURCE_GLOBS
            if glob not in _LATER_GLOBS or any(_matches(glob, each) for each in listed)
        )
        return any(_matches(glob, path) for glob in (*used, *self.extra))

    def may_hold_named(self, folder: str) -> bool:
        """Whether a named path can lie below the folder ``folder``, so a walk enters it though a rule ignores it."""
        parts = folder.split("/")
        patterns = (*_NAMED_GLOBS, *self.inputs)
        return any(_may_match_below(pattern.split("/"), parts) for pattern in patterns)

    def may_hold(self, folder: str) -> bool:
        """Whether any source path can lie below the folder ``folder``, so a walk enters it."""
        parts = folder.split("/")
        patterns = (*_NAMED_GLOBS, *self.inputs, *_SOURCE_GLOBS, *self.extra)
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
    """One captured file: its blob and its git file mode, and for a regular file the permission bits it had on
    disk, which a write plan that rewrites it installs again: git's mode keeps only the executable bit."""

    oid: pygit2.Oid
    mode: FileMode
    permissions: int | None = None


@dataclass(frozen=True)
class Captured:
    """A capture: each path of the set, relative to the worktree root, with its file, or None when it is absent;
    and a ``save.source_ignored`` warning for each named path a rule hides."""

    files: Mapping[str, CapturedFile | None]
    findings: tuple[Finding, ...] = ()

    def blobs(self) -> list[pygit2.Oid]:
        """The blob of each captured file."""
        return [file.oid for file in self.files.values() if file is not None]


@dataclass
class _Listing:
    """What one walk saw: the folders it listed and those it entered, the folders it left out on purpose (never
    source, a nested repository, or ignored with no named path below), each file and link, and the links among
    them, whatever they point to. A link is listed as a file, never as a folder, entered or left out."""

    entered: set[str] = field(default_factory=set)
    folders: set[str] = field(default_factory=set)
    pruned: set[str] = field(default_factory=set)
    files: list[str] = field(default_factory=list)
    links: set[str] = field(default_factory=set)

    def shows_absent(self, path: str) -> bool:
        """Whether the walk shows that ``path``, which it didn't list as a file, is absent: a folder of it isn't
        listed, or was left out on purpose, or every folder of it was entered. The spelling the folder lists is the
        one on disk, so a path that a case- or normalisation-insensitive volume would open as another listed
        name is absent too. False when a folder of the path is a link, whatever it points to, a folder, a file or
        nothing: what lies below it is never known from the walk, so it is read, and refused."""
        parts = path.split("/")
        for depth in range(1, len(parts)):
            folder = "/".join(parts[:depth])
            if folder in self.links:
                return False
            if folder not in self.entered:
                return folder not in self.folders or folder in self.pruned
        return True


@dataclass(frozen=True)
class _Staged:
    """A path as an attempt captured it: its file, or None, and the stamp of what was there, or None when absent."""

    file: CapturedFile | None
    stamp: Stamp | None


@dataclass(frozen=True)
class _Source:
    """The paths a walk makes source under a pair of rules: the named paths and the glob matches no rule hides."""

    named: frozenset[str]
    matched: frozenset[str]

    def paths(self) -> frozenset[str]:
        return self.named | self.matched


@dataclass(frozen=True)
class Widened:
    """What a named save adds to a capture: more project-relative paths to capture as named paths (``also``), such
    as the ``.gitignore`` it writes, and more trees whose source paths and config join the path set as H's do
    (``history``), such as the H0 it builds on, so a source file of H0 deleted since is recorded as absent."""

    also: tuple[str, ...] = ()
    history: tuple[pygit2.Tree, ...] = ()


def capture(  # noqa: PLR0913 - the store, the folder and its path, H, what widens it and whether it is bounded
    repo: pygit2.Repository,
    folder: Path,
    project_path: str,
    head: pygit2.Tree | None,
    widened: Widened | None = None,
    *,
    bounded: bool,
) -> Captured | Finding:
    """Capture the source of the project in ``folder``, which lies at ``project_path`` in the worktree of ``repo``,
    against H's tree ``head`` (None when ``<W>/head`` is absent), and what ``widened`` adds. ``bounded`` is a named
    save's: the glob matches together are bounded (``save.source_too_large``); a draft and a restore's plan take
    what is there, so no bound keeps a user from an autosave or from a recovery. Source that changes on
    every attempt gives ``save.files_changing`` naming a path that moved; a folder of a source path that is a link
    ``record.path_refused``, as is a folder at a named path or at a file of H's taken as absent, or a FIFO at a
    source path; a file past its cap ``record.too_large``; and a folder or file the operating system won't search
    or read ``record.unreadable``. The caller holds the project lock."""
    prefix = "" if project_path == "." else f"{project_path}/"
    widened = widened or Widened()
    trees = tuple(tree for tree in (head, *widened.history) if tree is not None)
    try:
        with project_root(folder) as root:
            run = _Capture(repo, root, prefix, trees, widened.also, bounded=bounded)
            moved = ""
            for _ in range(1 + RESTAGES):
                try:
                    return run.attempt()
                except Moved as changed:
                    moved = changed.path
            return _changing(moved)
    except _Refused as refused:
        return refused.finding
    except (LinkedFolder, NotAFile, TooLarge, Unreadable) as refused:
        return _refusal(refused)


def _refusal(refused: LinkedFolder | NotAFile | TooLarge | Unreadable) -> Finding:
    if isinstance(refused, LinkedFolder):
        return _linked(refused.path)
    if isinstance(refused, NotAFile):
        return _not_a_file(refused.path, refused.what)
    if isinstance(refused, TooLarge):
        return _too_large(refused.path, refused.cap)
    return _unreadable(refused.path, refused.reason)


class _Capture:
    """One capture's attempts, each a whole snapshot: an attempt that sees anything move raises :class:`Moved`."""

    def __init__(  # noqa: PLR0913 - capture's own arguments, opened
        self,
        repo: pygit2.Repository,
        root: int,
        prefix: str,
        trees: tuple[pygit2.Tree, ...],
        also: tuple[str, ...],
        *,
        bounded: bool,
    ) -> None:
        self.repo = repo
        self.bounded = bounded
        self.preflight: dict[str, Stamp | None] = {}
        self.globbed_read = 0
        self.also = SourceRules(inputs=also)
        self.root = root
        self.prefix = prefix
        self.head_paths = tuple(sorted({path for tree in trees for path in _in_head(tree, prefix)}))
        self.head_rules = tuple(_head_rules(tree, prefix) for tree in trees)

    def attempt(self) -> Captured:
        """Read ``benchhand.toml``, if the project folder lists that exact name, once and take the rules from the
        bytes it stages: a name that only a case-insensitive volume would open as it is a file of its own to the
        walk, never a second entry for the config. Walk; stage each path of the
        set; then walk again and stat every staged path, and hash again each one a coarse clock could hide a
        write to. Anything that moved raises :class:`Moved`, so the capture holds files that coexisted."""
        started = time.time_ns()
        config = self._read(CONFIG_FILE) if CONFIG_FILE in entries(self.root) else None
        staged = {CONFIG_FILE: self._staged(CONFIG_FILE, config)} if config is not None else {}
        own = source_rules(config.data if config is not None and config.kind == "file" else None)
        declared = declared_models(self.root)
        rules = (own, *self.head_rules, self.also, SourceRules(inputs=declared))
        source, listing = self._source(rules)
        to_read, absent = self._historical(source, listing, rules)
        if (
            CONFIG_FILE in source.paths() and CONFIG_FILE not in staged
        ):  # it appeared since the rules were taken
            raise Moved(CONFIG_FILE)
        self.preflight = self._bound_globbed(
            source.matched | {path for path in to_read if not any(r.named(path) for r in rules)}
        )
        self.globbed_read = 0
        for path in sorted((source.paths() | to_read) - set(staged)):
            staged[path] = self._staged(path, self._read(path))
        self._recheck(rules, source, staged, started)
        if (again := declared_models(self.root)) != declared:  # a part.toml changed its model since
            raise Moved(min(set(again) ^ set(declared)))
        files: dict[str, CapturedFile | None] = {self.prefix + CONFIG_FILE: None}  # absent unless staged
        files.update((self.prefix + path, kept.file) for path, kept in staged.items())
        files.update((self.prefix + path, None) for path in absent)
        ignored = [
            path
            for path in sorted(source.named)
            if staged[path].file and self.repo.path_is_ignored(self.prefix + path)
        ]
        return Captured(dict(sorted(files.items())), tuple(_ignored(path) for path in ignored))

    def _source(self, rules: tuple[SourceRules, ...]) -> tuple[_Source, _Listing]:
        listing = _walk(self._walker(rules), self.root)
        named: set[str] = set()
        matched: set[str] = set()
        for path in listing.files:
            if any(r.named(path) for r in rules) or (
                path in listing.links and is_exploration_container(path)
            ):
                named.add(path)
            elif any(r.glob_matched(path) for r in rules) and not self.repo.path_is_ignored(
                self.prefix + path
            ):
                matched.add(path)
        referenced = self._referenced(named, listing)
        return _Source(frozenset(named | referenced), frozenset(matched - referenced)), listing

    def _referenced(self, named: set[str], listing: _Listing) -> set[str]:
        """Each sketch a round of ``named`` names that the walk listed as a file: a named path, so an ignore rule
        never drops an image a round names, and a folder at one is :class:`NotAFile`, as at any named path. A round
        that can't be read here names none; its staging says why."""
        found: set[str] = set()
        listed = frozenset(listing.files)
        for path in sorted(named):
            place = exploration_path(path)
            if place is None or place[1] is None:
                continue
            for sketch in _round_sketches(self.root, path):
                candidate = f"{EXPLORATIONS_DIR}/{place[0]}/{sketch}"
                if candidate in listing.folders:
                    self._refuse(NotAFile(candidate, "a folder"))
                if candidate in listed:
                    found.add(candidate)
        return found

    def _historical(
        self, source: _Source, listing: _Listing, rules: tuple[SourceRules, ...]
    ) -> tuple[set[str], set[str]]:
        """H's source paths the walk didn't find as source: those to read, below a folder the walk didn't enter,
        and those absent. A glob match a rule now hides is absent unread, and so is a path the walk shows absent,
        a spelling a case-insensitive volume would open as the listed one included. Before a path is taken as
        absent, a folder, FIFO, socket or device at it is :class:`NotAFile`: a file a version holds is never
        taken as deleted because something that isn't a file replaced it."""
        to_read: set[str] = set()
        absent: set[str] = set()
        for path in self.head_paths:
            named = any(r.named(path) for r in rules) or is_exploration_container(path)
            if path in source.paths() or not (named or any(r.glob_matched(path) for r in rules)):
                continue
            hidden = not named and self.repo.path_is_ignored(self.prefix + path)
            if hidden or listing.shows_absent(path):
                self._refuse_unless_file(path)
                absent.add(path)
            else:
                to_read.add(path)
        return to_read, absent

    def _bound_globbed(self, globbed: Iterable[str]) -> dict[str, Stamp | None]:
        """For a bounded capture, the stamp of each glob match of ``globbed``, None for one gone meanwhile, each
        staged only while it still has it (:meth:`_read`); refuse the save, before any file is read, when they are
        more than :data:`GLOB_SOURCE_MAX_FILES` files or their sizes together past :data:`GLOB_SOURCE_CAP_BYTES`:
        one stat each, the files counted before the first. Nothing for a capture that isn't bounded."""
        if not self.bounded:
            return {}
        paths = sorted(globbed)
        if len(paths) > GLOB_SOURCE_MAX_FILES:
            raise _Refused(_too_many_globbed())
        stamps: dict[str, Stamp | None] = {}
        total = 0
        for path in paths:
            stamps[path] = found = probe(self.root, path)
            total += 0 if found is None else found[2]
            if total > GLOB_SOURCE_CAP_BYTES:
                raise _Refused(_globbed_too_large(path))
        return stamps

    def _staged(self, path: str, entry: Entry | None) -> _Staged:
        if entry is None:
            return _Staged(None, None)
        if not entry.steady:
            raise Moved(path)
        if entry.kind == "link":
            return _Staged(CapturedFile(self.repo.create_blob(entry.data), FileMode.LINK), entry.stamp)
        if entry.kind != "file":
            raise NotAFile(path, kind_of(entry.mode))
        mode = FileMode.BLOB_EXECUTABLE if entry.mode & stat.S_IXUSR else FileMode.BLOB
        captured = CapturedFile(self.repo.create_blob(entry.data), mode, stat.S_IMODE(entry.mode))
        return _Staged(captured, entry.stamp)

    def _recheck(
        self, rules: tuple[SourceRules, ...], source: _Source, staged: Mapping[str, _Staged], started: int
    ) -> None:
        again, _ = self._source(rules)
        if again != source:
            raise Moved(min((again.named ^ source.named) | (again.matched ^ source.matched)))
        for path, kept in staged.items():
            if probe(self.root, path) != kept.stamp:
                raise Moved(path)
            if kept.file is not None and kept.stamp is not None and _coarse(kept.stamp, started):
                entry = load(self.root, path, self._cap(path))
                if entry is None or not entry.steady or pygit2.hash(entry.data) != kept.file.oid:
                    raise Moved(path)

    def _read(self, path: str) -> Entry | None:
        """The entry at ``path``, read under its cap. A glob match the preflight stamped is read only while it has
        that stamp, else it :class:`Moved` and the attempt starts again with a new preflight; and the glob matches
        read stay within :data:`GLOB_SOURCE_CAP_BYTES` together, whatever a file does while it is read."""
        if path not in self.preflight:
            return _read_source(self.root, path)
        expected = self.preflight[path]
        if expected is None:  # gone at the preflight: what is there now was never counted
            raise Moved(path)
        cap, room = _cap(path), GLOB_SOURCE_CAP_BYTES - self.globbed_read
        try:
            entry = load(self.root, path, min(cap, room), expected)
        except TooLarge:
            if room < cap:
                raise _Refused(_globbed_too_large(path)) from None
            raise
        self.globbed_read += 0 if entry is None else len(entry.data)
        return entry

    def _cap(self, path: str) -> int:
        return _cap(path)

    def _walker(self, rules: tuple[SourceRules, ...]) -> _Walker:
        """The walk, which for a bounded capture stops once it has listed more glob matches than a save takes."""
        return _Walker(self.repo, self.prefix, rules, GLOB_SOURCE_MAX_FILES if self.bounded else None)

    def _refuse(self, refused: NotAFile) -> None:
        """Stop the capture at ``refused``: a path the record keeps as a file holds something else."""
        raise refused

    def _refuse_unless_file(self, path: str) -> None:
        _refuse_unless_file(self.root, path)


@dataclass(frozen=True)
class ProjectFiles:
    """The live project as a save would capture it, for a read that writes no blob: ``files``, each project file a
    loader reads by its project-relative path, with its bytes; ``held``, every path read that a save would capture
    as a file or a link, the ``[build.inputs]`` files included; and ``links``, those of them that are links."""

    files: Mapping[str, bytes]
    held: frozenset[str]
    links: frozenset[str]
    sketches: Mapping[str, str] = field(default_factory=dict)
    """The sha256 of each sketch a save would capture, by its path, its bytes read one at a time and never kept."""


def project_files(
    repo: pygit2.Repository, folder: Path, project_path: str, history: tuple[pygit2.Tree, ...] = ()
) -> ProjectFiles | Finding:
    """The project files a loader reads of the project in ``folder``, which lies at ``project_path`` in the worktree
    of ``repo``, as they are on disk now, and the ``[build.inputs]`` files a save would capture, so
    ``derive_entities`` and the input checks over them give what a save of this folder would. It takes no lock and
    writes no blob, ref or file. The path set is a capture's over the current ``benchhand.toml`` and each tree of
    ``history``, as a named save's is over ``<W>/head`` and the pinned ``HEAD``, so a project file that only an
    older config's rules make source is read as the next save would keep it. Other source, such as a STEP model,
    isn't read. The snapshot is as whole as a capture's (restaged up to :data:`RESTAGES` times, then
    ``save.files_changing``); a project file that is a link, or below a folder that is a link whatever it points to,
    is ``record.path_refused``; a project file past the TOML cap a loader reads is ``record.too_large``, as are all
    of them together past :data:`PROJECT_FILES_CAP`, and an input past its own; and a folder or file the operating
    system won't search or read ``record.unreadable``."""
    prefix = "" if project_path == "." else f"{project_path}/"
    try:
        with project_root(folder) as root:
            run = _Reading(repo, root, prefix, history)
            moved = ""
            for _ in range(1 + RESTAGES):
                try:
                    run.attempt()
                    return ProjectFiles(
                        dict(run.kept), frozenset(run.held), frozenset(run.links), dict(run.sketches)
                    )
                except Moved as changed:
                    moved = changed.path
            return _changing(moved)
    except _Refused as refused:
        return refused.finding
    except (LinkedFolder, NotAFile, TooLarge, Unreadable) as refused:
        return _refusal(refused)


class _Refused(Exception):
    """A read of the project files that stops with ``finding``."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


class _Reading(_Capture):
    """:class:`_Capture` over the project files and the ``[build.inputs]`` files alone, keeping the project files'
    bytes in memory where a capture stages blobs, so a read writes no blob. Each attempt starts ``kept`` again."""

    def __init__(
        self, repo: pygit2.Repository, root: int, prefix: str, history: tuple[pygit2.Tree, ...]
    ) -> None:
        super().__init__(repo, root, prefix, history, (), bounded=False)
        self.kept: dict[str, bytes] = {}
        self.held: set[str] = set()
        self.links: set[str] = set()
        self.sketches: dict[str, str] = {}
        self.total = 0

    def attempt(self) -> Captured:
        self.kept = {}
        self.held = set()
        self.links = set()
        self.sketches = {}
        self.total = 0
        return super().attempt()

    def _source(self, rules: tuple[SourceRules, ...]) -> tuple[_Source, _Listing]:
        source, listing = super()._source(rules)
        for path in sorted(listing.links):  # a link, whatever it points to, is never entered
            if any(r.may_hold_named(path) for r in rules):
                raise _Refused(_link_refused(path, "a folder of project files"))
        named = frozenset(path for path in source.named if _wanted(path, rules))
        matched = frozenset(path for path in source.matched if _wanted(path, rules))
        return _Source(named, matched), listing

    def _historical(
        self, source: _Source, listing: _Listing, rules: tuple[SourceRules, ...]
    ) -> tuple[set[str], set[str]]:
        to_read, absent = super()._historical(source, listing, rules)
        return {path for path in to_read if _wanted(path, rules)}, absent

    def _read(self, path: str) -> Entry | None:
        return load(self.root, path, self._cap(path))

    def _cap(self, path: str) -> int:
        """A file a loader reads has the cap its loader reads it under, whatever rule makes it source."""
        return TOML_CAP_BYTES if is_project_file(path) else _cap(path)

    def _staged(self, path: str, entry: Entry | None) -> _Staged:
        if entry is None:
            return _Staged(None, None)
        if not entry.steady:
            raise Moved(path)
        if entry.kind == "link":
            if is_project_file(path):
                raise _Refused(_link_refused(path, "a project file"))
            self.held.add(path)
            self.links.add(path)
            self._digest(path, entry.data)
            return _Staged(CapturedFile(pygit2.hash(entry.data), FileMode.LINK), entry.stamp)
        if entry.kind != "file":
            raise NotAFile(path, kind_of(entry.mode))
        self.held.add(path)
        if is_project_file(path):
            self.total += len(entry.data)
            if self.total > PROJECT_FILES_CAP:
                raise _Refused(_files_too_large())
            self.kept[path] = entry.data
        self._digest(path, entry.data)
        return _Staged(CapturedFile(pygit2.hash(entry.data), FileMode.BLOB), entry.stamp)

    def _digest(self, path: str, data: bytes) -> None:
        """Keep the sha256 of a sketch, which a round's entity holds, and never its bytes, so the read holds no more
        than one sketch at a time and no sketch counts toward :data:`PROJECT_FILES_CAP`."""
        if is_sketch_path(path):
            self.sketches[path] = hashlib.sha256(data).hexdigest()


def _wanted(path: str, rules: tuple[SourceRules, ...]) -> bool:
    """Whether a read of the project files reads ``path``: a project file, a sketch, whose digest a round's entity
    holds, or a ``[build.inputs]`` file."""
    return is_project_file(path) or is_sketch_path(path) or any(path in r.inputs for r in rules)


def _refuse_unless_file(root: int, path: str) -> None:
    """Raise :class:`NotAFile` when a folder, a FIFO, a socket or a device is at ``path``, which a version holds as
    a file. Below a link, nothing is followed, so the path stays absent as before. A folder the operating system
    won't search leaves what is there unknown, and a save can't tell a deletion from a file hidden there, so
    :class:`Unreadable` propagates and the save is ``record.unreadable``."""
    try:
        found = probe(root, path)
    except LinkedFolder:
        return
    if found is not None and not (stat.S_ISREG(found[5]) or stat.S_ISLNK(found[5])):
        raise NotAFile(path, kind_of(found[5]))


@dataclass(frozen=True)
class InventoryBounds:
    """The bounds of one :func:`source_inventory`: the most files it lists, the most bytes it reads to digest them,
    all files together, and the most folder entries its walk looks at."""

    files: int
    bytes: int
    entries: int


@dataclass(frozen=True)
class LeftOut:
    """A source path an inventory can't list, and why: ``link``, a link, which a save keeps as its target;
    ``other``, not a regular file, but ``detail``, such as a folder or a FIFO, where the record keeps a file;
    ``too_large``, past ``cap``; ``unreadable``, refused by the operating system for
    ``detail``; ``linked_folder``, below the link ``detail``; or ``unreadable_folder``, a folder the walk couldn't
    list for ``detail``, so none of its files is listed."""

    path: str
    why: str
    detail: str = ""
    cap: int = 0


@dataclass(frozen=True)
class SourceInventory:
    """What a save of the project would capture, read and never staged: ``files``, each regular source file by its
    project-relative path with the sha256 of its bytes, in path order and at most the bound's files; ``left_out``,
    each source path or folder it can't list; ``over``, how many more source paths the file bound left out; and
    whether the walk stopped at its entry bound, or the reads at their byte bound."""

    files: Mapping[str, str]
    left_out: tuple[LeftOut, ...]
    over: int
    entries_stopped: bool
    bytes_stopped: bool

    @property
    def complete(self) -> bool:
        """Whether ``files`` holds every file the save would capture: nothing left out and no bound reached."""
        return not (self.left_out or self.over or self.entries_stopped or self.bytes_stopped)


def source_inventory(
    repo: pygit2.Repository,
    folder: Path,
    project_path: str,
    widened: Widened,
    bounds: InventoryBounds,
) -> SourceInventory | Finding:
    """The source a capture of the project in ``folder`` would take, by :func:`capture`'s own walk, rules and reads
    over the trees and named paths of ``widened``, as a named save widens it (``<W>/head``'s tree and H0's, and its
    ``.gitignore``), with nothing written: no blob, ref or file, and no lock taken. Where a capture
    stops at a source file or a folder below the project folder that it can't take, or refuses a path the record
    keeps as a file that holds a folder or a FIFO, the inventory leaves it out, names it in ``left_out`` and goes on. A source file that moves on every attempt is ``save.files_changing``, and a
    project folder that can't be read ``record.unreadable``, as a capture's."""
    prefix = "" if project_path == "." else f"{project_path}/"
    try:
        with project_root(folder) as root:
            run = _Inventory(repo, root, prefix, widened, bounds)
            moved = ""
            for _ in range(1 + RESTAGES):
                try:
                    run.attempt()
                    return run.inventory()
                except Moved as changed:
                    moved = changed.path
            return _changing(moved)
    except (LinkedFolder, NotAFile, TooLarge, Unreadable) as refused:
        return _refusal(refused)


def _round_sketches(root: int, path: str) -> list[str]:
    """The sketch paths the round at ``path`` names, read under the TOML cap with no link followed; none for a round
    that isn't a readable TOML file."""
    try:
        entry = load(root, path, TOML_CAP_BYTES)
    except (LinkedFolder, TooLarge, Unreadable):
        return []
    if entry is None or entry.kind != "file":
        return []
    try:
        document = tomllib.loads(entry.data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return []
    return sketch_names(document)


def declared_models(root: int) -> tuple[str, ...]:
    """The project path of the model each ``parts/<PN>/part.toml`` below the project folder ``root`` declares, in
    path order: a named path, as a ``[build.inputs]`` file is, so a model below its part's folder (``model =
    "src/model.py"``) is source as ``model.py`` is (bead bhn-ncwza). Each ``part.toml`` is read under the TOML cap
    with no link followed; a ``parts`` folder or part folder that is a link, and a ``part.toml`` that can't be read
    or isn't TOML, declares none here, and a model outside its part's folder none at all (:func:`declared_model`)."""
    try:
        fd = os.open(_PARTS, _SEARCH, dir_fd=root)
    except OSError:
        return ()
    try:
        with os.scandir(fd) as found:
            parts = sorted(each.name for each in found if each.is_dir(follow_symlinks=False))
    except OSError:
        return ()
    finally:
        os.close(fd)
    declared: set[str] = set()
    for pn in parts:
        try:
            entry = load(root, f"{_PARTS}/{pn}/{_PART_TOML}", TOML_CAP_BYTES)
        except (LinkedFolder, TooLarge, Unreadable):
            continue
        if (
            entry is not None
            and entry.kind == "file"
            and (model := declared_model(pn, entry.data)) is not None
        ):
            declared.add(model)
    return tuple(sorted(declared))


def declared_model(pn: str, data: bytes) -> str | None:
    """The project path of the model the ``part.toml`` of part ``pn``, of bytes ``data``, declares, normalised as
    the build resolves it below the part's folder (``kernel.part_plan``); None when it declares none, isn't TOML,
    or names a path that is absent, holds a backslash or leaves the part's folder."""
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError):
        return None
    model = document.get("model")
    folder = f"{_PARTS}/{pn}/"
    if not isinstance(model, str) or not model or model.startswith("/") or "\\" in model:
        return None
    path = posixpath.normpath(folder + model)
    return path if path.startswith(folder) else None


def _sketches_folder(path: str) -> bool:
    """Whether ``path`` is the ``sketches`` folder of an exploration, which the walk enters though a rule ignores
    it, as a sketch a round names is a named path."""
    parts = path.split("/")
    return len(parts) == 3 and parts[0] == EXPLORATIONS_DIR and parts[2] == SKETCHES_DIR


def linked_project_file(links: Iterable[str]) -> Finding | None:
    """``record.path_refused`` for the first of ``links``, the project-relative paths a capture holds as links, that
    is a project file a loader reads, or None: a save never reads one through its link, as a read of the project
    files never does, and the capture keeps it as a link for a draft alone."""
    linked = sorted(path for path in links if is_project_file(path))
    return _link_refused(linked[0], "a project file") if linked else None


def _link_refused(path: str, what: str) -> Finding:
    message = (
        f"{path} is a link, and it stands for {what}, so it isn't read through; replace the link with the "
        "file or folder it points to, then try again"
    )
    return error("record.path_refused", path, message, subject="source")


def _too_many_globbed() -> Finding:
    message = (
        f"the glob matches (lib/**, assets/**, explorations/** and [source] extra) are more than "
        f"{GLOB_SOURCE_MAX_FILES:,} files, the most a save captures together, so nothing was captured"
    )
    action = "move what isn't source out of those folders, or narrow [source] extra in benchhand.toml, then save again"
    return error(SOURCE_TOO_LARGE, ".", message, subject="source", action=action)


def _globbed_too_large(path: str) -> Finding:
    message = (
        f"the glob matches (lib/**, assets/**, explorations/** and [source] extra) are past "
        f"{GLOB_SOURCE_CAP_BYTES:,} bytes together at {path}, so nothing was captured"
    )
    action = (
        "move large files that aren't source out of those folders, or narrow [source] extra in benchhand.toml, "
        "then save again"
    )
    return error(SOURCE_TOO_LARGE, path, message, subject="source", action=action)


def _files_too_large() -> Finding:
    message = (
        f"the project files together are past the limit of {PROJECT_FILES_CAP:,} bytes a loader reads at once, so "
        "none was read"
    )
    return error("record.too_large", ".", message, subject="source")


def _read_source(root: int, path: str) -> Entry | None:
    """The entry at the source path ``path``, read under its cap."""
    return load(root, path, _cap(path))


def _cap(path: str) -> int:
    """The most bytes of ``path`` read: a project file a loader reads has the TOML cap, other source its own."""
    if path in _NAMED_FILES or any(_matches(glob, path) for glob in _TEXT_GLOBS):
        return TOML_CAP_BYTES
    return SOURCE_CAP_BYTES


def _coarse(stamp: Stamp, started: int) -> bool:
    """Whether a write during the attempt could leave ``stamp`` as it was: its mtime or ctime falls within
    ``COARSE_NS`` of the attempt's start, the granularity of the coarsest clock a volume keeps (FAT's 2 s)."""
    return max(stamp[3], stamp[4]) >= started - COARSE_NS  # mtime_ns, ctime_ns


def _head_rules(head: pygit2.Tree | None, prefix: str) -> SourceRules:
    if head is None:
        return SourceRules()
    with contextlib.suppress(KeyError):
        entry = head[prefix + CONFIG_FILE]
        if isinstance(entry, pygit2.Blob) and entry.size <= TOML_CAP_BYTES:
            return source_rules(entry.data)
    return SourceRules()


def _in_head(head: pygit2.Tree | None, prefix: str) -> tuple[str, ...]:
    """The paths of H's tree under the project folder."""
    if head is None:
        return ()
    subtree: object = head
    if prefix:
        try:
            subtree = head[prefix.rstrip("/")]
        except KeyError:
            return ()
    if not isinstance(subtree, pygit2.Tree):
        return ()
    return tuple(_tree_paths(subtree, ""))


def _tree_paths(tree: pygit2.Tree, base: str) -> Iterator[str]:
    """The path of each blob and link below ``tree``. A git link, a submodule, is never source: the walk doesn't
    enter a nested repository, so a capture neither reads it nor records it as absent, and a tree built on H0
    keeps it as H0 holds it."""
    for entry in tree:
        path = f"{base}{entry.name}"
        if isinstance(entry, pygit2.Tree):
            yield from _tree_paths(entry, f"{path}/")
        elif entry.filemode != FileMode.COMMIT:
            yield path


def _walk(walker: _Walker, root: int) -> _Listing:
    """Walk below the project folder ``root`` with ``walker``, through the descriptor every read uses, so the walk and
    the reads see one folder. A walk enters no linked folder, nested repository, folder that can hold no source,
    folder that is never source, or ignored folder that can hold no named path. A link is listed as a file whatever
    it points to, and never entered. A folder it can't list stops the capture with :class:`Unreadable`, and a folder
    at a named path with :class:`NotAFile`, so the files they stand for are never taken for deleted."""
    top = _open_folder(root, ".", ".")
    try:
        walker.scan(top, "")
    finally:
        os.close(top)
    return walker.listing


def _open_folder(parent: int, name: str, path: str) -> int:
    try:
        return os.open(name, _SEARCH, dir_fd=parent)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):  # replaced since it was listed
            raise Moved(path) from error
        raise Unreadable(path, error) from error


class _Walker:
    """One walk: the listing it builds, under the repository's ignore rules and the source rules."""

    def __init__(
        self, repo: pygit2.Repository, prefix: str, rules: tuple[SourceRules, ...], most: int | None = None
    ) -> None:
        self.repo = repo
        self.prefix = prefix
        self.rules = rules
        self.listing = _Listing()
        self.most = most
        """With a number, the walk refuses the save once it lists more glob matches outside ``explorations/``,
        whose files a round may name as sketches, so a huge tree is never listed whole."""
        self.globbed = 0

    def scan(self, fd: int, base: str) -> None:
        """List the folder ``base`` (``""`` or ending in ``/``) held by ``fd``, and enter each folder worth it."""
        self.listing.entered.add(base.rstrip("/"))
        try:
            with os.scandir(fd) as found:
                children = self._children(found)
        except OSError as error:
            raise Unreadable(base.rstrip("/") or ".", error) from error
        for child in children:
            path = f"{base}{child.name}"
            if child.is_symlink():
                self._file(path)  # a link is a leaf, whatever it points to
                self.listing.links.add(path)
            elif child.is_dir(follow_symlinks=False):
                self._folder(fd, child.name, path)
            else:
                self._file(path)

    def _file(self, path: str) -> None:
        """List the file or link ``path``, and count it when it is a glob match the bound counts."""
        self.listing.files.append(path)
        if self.most is None or path.partition("/")[0] == EXPLORATIONS_DIR:
            return
        rules = self.rules
        if any(r.named(path) for r in rules) or not any(r.glob_matched(path) for r in rules):
            return
        if not self.repo.path_is_ignored(self.prefix + path):
            self.globbed += 1
            if self.globbed > self.most:
                raise _Refused(_too_many_globbed())

    def _folder(self, parent: int, name: str, path: str) -> None:
        """List the folder ``path``, and enter it when it is worth it. A folder at a named path, a record file's
        name, is never a folder of source: it is refused, and never entered."""
        self.listing.folders.add(path)
        if any(r.named(path) for r in self.rules):
            self._refuse(NotAFile(path, "a folder"))
            self.listing.pruned.add(path)
        elif self._enters(parent, name, path):
            self._enter(parent, name, path)
        else:
            self.listing.pruned.add(path)

    def _refuse(self, refused: NotAFile) -> None:
        """Stop the walk at ``refused``, a folder at a named path."""
        raise refused

    def _children(self, found: Iterator[os.DirEntry[str]]) -> list[os.DirEntry[str]]:
        """The entries of one folder the walk looks at: all of them."""
        return list(found)

    def _enter(self, parent: int, name: str, path: str) -> None:
        fd = _open_folder(parent, name, path)
        try:
            self.scan(fd, f"{path}/")
        finally:
            os.close(fd)

    def _enters(self, parent: int, name: str, path: str) -> bool:
        rules = self.rules
        if _excluded(path) or not any(r.may_hold(path) for r in rules) or _nested_repository(parent, name):
            return False
        return (
            not self.repo.path_is_ignored(f"{self.prefix}{path}/")
            or any(r.may_hold_named(path) for r in rules)
            or _sketches_folder(path)
        )


def _nested_repository(parent: int, name: str) -> bool:
    try:
        os.stat(f"{name}/{_GIT}", dir_fd=parent, follow_symlinks=False)
    except OSError:
        return False
    return True


def _excluded(path: str) -> bool:
    parts = path.split("/")
    return parts[0] in _NOT_SOURCE or _GIT in parts or is_junk(PurePosixPath(path))


def glob_matches(pattern: str, path: str) -> bool:
    """Whether the project-relative ``path`` matches the glob ``pattern`` of a ``benchhand.toml`` list, such as
    ``[source] no_redistribute``, as the capture matches its own globs."""
    return _matches(pattern, path)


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


def _changing(path: str) -> Finding:
    message = (
        f"{path} changed during each of {1 + RESTAGES} captures, so nothing was captured; "
        "let the program writing it finish, then try again"
    )
    return error(FILES_CHANGING, path, message, subject="source")


def _ignored(path: str) -> Finding:
    message = (
        f"{path} is source, so it is captured, though a git ignore rule hides it; "
        "git add leaves it out of a commit of your own until git add -f"
    )
    return warning(SOURCE_IGNORED, path, message, subject="source")


def _linked(path: str) -> Finding:
    message = (
        f"{path} is a link, so the source below it that the last draft holds isn't read through it; "
        "replace the link with the folder, then try again"
    )
    return error("record.path_refused", path, message, subject="source")


def _not_a_file(path: str, what: str) -> Finding:
    message = (
        f"{path} is {what}, where the project keeps a file, so nothing was captured and the file a version holds "
        "there isn't taken as deleted; put the file back, or remove what is there to delete it, then try again"
    )
    return error("record.path_refused", path, message, subject="source")


def _too_large(path: str, cap: int) -> Finding:
    message = f"{path} is past the limit of {cap:,} bytes for one source file, so nothing was captured"
    return error("record.too_large", path, message, subject="source")


def _unreadable(path: str, reason: str) -> Finding:
    message = f"{path} can't be read: {reason}; nothing was captured, so none of its files counts as deleted"
    return error("record.unreadable", path, message, subject="source")


_UNREAD = Entry("unread", (0, 0, 0, 0, 0, 0))
"""The entry of a source path an inventory doesn't read: left out, or past a bound."""


class _InventoryWalker(_Walker):
    """A capture's walk that looks at no more than ``room`` folder entries, and leaves out a folder below the project
    folder that it can't list, where a capture's stops."""

    def __init__(
        self, repo: pygit2.Repository, prefix: str, rules: tuple[SourceRules, ...], room: int
    ) -> None:
        super().__init__(repo, prefix, rules)
        self.room = room
        self.stopped = False
        self.unreadable: dict[str, str] = {}
        self.refused: dict[str, str] = {}

    def _refuse(self, refused: NotAFile) -> None:
        self.refused.setdefault(refused.path, refused.what)

    def _children(self, found: Iterator[os.DirEntry[str]]) -> list[os.DirEntry[str]]:
        children = list(itertools.islice(found, self.room + 1))
        if len(children) > self.room:
            self.stopped = True
            children = children[: self.room]
        self.room -= len(children)
        return children

    def _enter(self, parent: int, name: str, path: str) -> None:
        if self.stopped:
            self.listing.pruned.add(path)
            return
        try:
            super()._enter(parent, name, path)
        except Unreadable as refused:
            self.unreadable.setdefault(refused.path, refused.reason)
            below = f"{path}/"
            self.listing.entered = {
                seen for seen in self.listing.entered if seen != path and not seen.startswith(below)
            }
            self.listing.pruned.add(path)


class _Inventory(_Capture):
    """:class:`_Capture` that digests each source file it reads and stages no blob, leaves out what it can't take, and
    stops reading at its bounds. Each attempt starts again."""

    def __init__(
        self,
        repo: pygit2.Repository,
        root: int,
        prefix: str,
        widened: Widened,
        bounds: InventoryBounds,
    ) -> None:
        super().__init__(repo, root, prefix, widened.history, widened.also, bounded=False)
        self.bounds = bounds
        self.walker = _InventoryWalker(repo, prefix, (), bounds.entries)
        self._begin()

    def _begin(self) -> None:
        self.digests: dict[str, str] = {}
        self.left_out: dict[str, LeftOut] = {}
        self.unread: set[str] = set()
        self.over = 0
        self.total = 0
        self.bytes_stopped = False

    def attempt(self) -> Captured:
        self._begin()
        return super().attempt()

    def inventory(self) -> SourceInventory:
        """What the last attempt read, in path order: the first files up to the bound, and what it left out."""
        listed = sorted(self.digests)
        kept = listed[: self.bounds.files]
        folders = [
            LeftOut(path, "unreadable_folder", why) for path, why in sorted(self.walker.unreadable.items())
        ]
        left_out = {path: LeftOut(path, "other", what) for path, what in self.walker.refused.items()}
        left_out.update(self.left_out)
        return SourceInventory(
            {path: self.digests[path] for path in kept},
            (*folders, *(left_out[path] for path in sorted(left_out))),
            self.over + len(listed) - len(kept),
            self.walker.stopped,
            self.bytes_stopped,
        )

    def _walker(self, rules: tuple[SourceRules, ...]) -> _Walker:
        self.walker = _InventoryWalker(self.repo, self.prefix, rules, self.bounds.entries)
        return self.walker

    def _read(self, path: str) -> Entry | None:
        """The entry at ``path``, read under its cap and the bytes left of the bound; :data:`_UNREAD` for a path past
        a bound or one left out. One file past the file bound is read, so a config that sorts after it can't push
        the first files out (:meth:`inventory` cuts them to the bound)."""
        if self.bytes_stopped or len(self.digests) > self.bounds.files:
            self.over += not self.bytes_stopped
            self.unread.add(path)
            return _UNREAD
        cap = self._cap(path)
        room = self.bounds.bytes - self.total
        try:
            return load(self.root, path, min(cap, room))
        except TooLarge:
            if room < cap:
                self.bytes_stopped = True
                self.unread.add(path)
                return _UNREAD
            return self._leave(LeftOut(path, "too_large", cap=cap))
        except LinkedFolder as linked:
            return self._leave(LeftOut(path, "linked_folder", linked.path))
        except Unreadable as refused:
            return self._leave(LeftOut(path, "unreadable", refused.reason))

    def _refuse(self, refused: NotAFile) -> None:
        """Leave out ``refused``, a path the record keeps as a file that holds something else, where a save stops."""
        self.left_out.setdefault(refused.path, LeftOut(refused.path, "other", refused.what))

    def _refuse_unless_file(self, path: str) -> None:
        """A capture's check of a path of H's it takes as absent, which leaves out what a save stops at: a folder or
        a FIFO there, or a folder the system won't search, unless the walk already names that folder."""
        try:
            super()._refuse_unless_file(path)
        except NotAFile as refused:
            self._refuse(refused)
        except Unreadable as refused:
            if not any(path.startswith(f"{folder}/") for folder in self.walker.unreadable):
                self._leave(LeftOut(path, "unreadable", refused.reason))

    def _leave(self, left: LeftOut) -> Entry:
        self.left_out[left.path] = left
        self.unread.add(left.path)
        return _UNREAD

    def _staged(self, path: str, entry: Entry | None) -> _Staged:
        if entry is None or entry is _UNREAD:
            return _Staged(None, None)
        if not entry.steady:
            raise Moved(path)
        if entry.kind == "link":  # which a save keeps as its target
            self.left_out[path] = LeftOut(path, "link")
            return _Staged(None, entry.stamp)
        if entry.kind != "file":
            self.left_out[path] = LeftOut(path, "other", kind_of(entry.mode))
            return _Staged(None, entry.stamp)
        self.total += len(entry.data)
        self.digests[path] = hashlib.sha256(entry.data).hexdigest()
        return _Staged(CapturedFile(pygit2.hash(entry.data), FileMode.BLOB), entry.stamp)

    def _recheck(
        self, rules: tuple[SourceRules, ...], source: _Source, staged: Mapping[str, _Staged], started: int
    ) -> None:
        """A capture's recheck of every path the attempt read: one left unread has no stamp to compare."""
        read = {path: kept for path, kept in staged.items() if path not in self.unread}
        super()._recheck(rules, source, read, started)
