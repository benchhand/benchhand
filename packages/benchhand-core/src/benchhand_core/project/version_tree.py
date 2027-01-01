# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version commit's tree and the pending save's worktree plan (design-v8.7 §§1, 3 Version commit, 5 Named save
steps 5 and 6; bead bhn-gp6tx.9) [C-55].

- **The tree** is H0's tree, or the empty tree in an unborn repository, with each captured source path replaced, or
  removed when the capture found it absent, ``<project>/.benchhand/version/`` replaced by the save's generated
  documents, and ``<project>/.gitignore`` holding the lines a named save adds. Every other path keeps its H0 entry,
  so the user's other work is never committed.
- **``.gitignore``** gets ``.benchhand/*``, ``!.benchhand/version/`` and ``exports/``, each only when no line of the
  captured file is that rule already, as git reads the line: trailing spaces that no backslash escapes don't count,
  and leading ones do. Existing rules are never rewritten. A captured link is left as it is.
- **B1** covers every object the tree adds: the generated blobs and ``.gitignore``'s, and the root tree with every
  tree along each captured, generated or removed path, so a new subtree under ``parts/``, ``lib/`` or ``assets/`` is
  synced before a ref names it.
- **The worktree plan** lists each path of ``.gitignore`` and ``.benchhand/version/**`` whose bytes C changes:
  ``expect`` is the captured ``.gitignore`` blob and H0's blob (or absent) for each generated file, ``target`` C's.
  A side with a file takes its mode as it is: the captured ``.gitignore``'s permission bits, on both sides, and an H0
  entry's mode, 0755 when executable; an addition takes 0644 (design-v8.7 §5 Write plans). A submodule (a gitlink)
  under ``.benchhand/version/`` is never a side: its commit is no blob, and step 8 skips a save that changes one.
- **Portable names** [O]: a captured path with a character Windows refuses (``<>:"|?*\\`` or a control
  character), a segment that ends in a dot or a space, a Windows device name, or two paths that differ only in case
  are ``save.path_not_portable``. So is a path the version tree holds, or a folder along it, that differs only in
  case from another entry of its folder there (:func:`case_clash`): the tree keeps H0's paths beside the captured
  ones, so a project folder renamed only in case and not committed yet would hold both spellings."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanPath
from pygit2.enums import FileMode

from benchhand_core.project.capture import Captured, CapturedFile
from benchhand_core.project.manifest import VERSION_DIR
from benchhand_core.record.finding import error

__all__ = [
    "GITIGNORE",
    "GITIGNORE_RULES",
    "PATH_NOT_PORTABLE",
    "PATH_TOO_LONG",
    "SOURCE_PATH_MAX",
    "VersionTree",
    "case_clash",
    "gitignore_bytes",
    "not_portable",
    "path_too_long",
    "version_tree",
]

GITIGNORE = ".gitignore"
GITIGNORE_RULES = (".benchhand/*", "!.benchhand/version/", "exports/")
PATH_NOT_PORTABLE = "save.path_not_portable"
PATH_TOO_LONG = "save.path_too_long"
SOURCE_ENTRY_PREFIX = "source/"
"""Where a source file sits in the handover zip: ``source/<project-relative path>``."""
ZIP_ENTRY_MAX = 4096
"""The longest zip entry path, in characters: ``PayloadPath`` in ``contracts/release/view.tsp``."""
SOURCE_PATH_MAX = ZIP_ENTRY_MAX - len(SOURCE_ENTRY_PREFIX)
"""The longest captured project-relative path, in characters, whose ``source/`` entry fits ``ZIP_ENTRY_MAX``."""
_REFUSED = re.compile(r'[<>:"|?*\\\x00-\x1f\x7f]')
_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}
)
_MODES = {FileMode.BLOB: 0o644, FileMode.BLOB_EXECUTABLE: 0o755}


def gitignore_bytes(existing: bytes | None) -> bytes:
    """``existing`` with each of :data:`GITIGNORE_RULES` that no line of it holds appended, one per line."""
    text = existing or b""
    lines = {_rule(line) for line in text.decode(errors="replace").splitlines()}
    missing = [rule for rule in GITIGNORE_RULES if rule not in lines]
    if not missing:
        return text
    if text and not text.endswith(b"\n"):
        text += b"\n"
    return text + "".join(f"{rule}\n" for rule in missing).encode()


def _rule(line: str) -> str:
    """The pattern git reads from the ``.gitignore`` line ``line``: its trailing spaces dropped unless a backslash
    escapes the last one; leading spaces are part of the pattern."""
    stripped = line.rstrip(" ")
    if stripped != line and stripped.endswith("\\"):
        return f"{stripped} "
    return stripped


def not_portable(paths: Iterable[str]) -> Finding | None:
    """``save.path_not_portable`` for the first captured project-relative path that Windows or a case-insensitive
    volume can't hold, or None."""
    seen: dict[str, str] = {}
    for path in sorted(paths):
        problem = _segment_problem(path)
        folded = path.casefold()
        if problem is None and folded in seen:
            problem = f"differs only in case from {seen[folded]}"
        if problem is not None:
            message = (
                f"{path} {problem}, so a host the project may move to can't hold it and no version is made"
            )
            return error(PATH_NOT_PORTABLE, path, message)
        seen[folded] = path
    return None


def path_too_long(paths: Iterable[str]) -> Finding | None:
    """``save.path_too_long`` for the first captured project-relative path of more than ``SOURCE_PATH_MAX``
    characters, whose ``source/`` entry no handover zip can hold, or None."""
    for path in sorted(paths):
        if len(path) > SOURCE_PATH_MAX:
            message = (
                f"the path {path[:64]}… is {len(path):,} characters, past the {SOURCE_PATH_MAX:,} a handover zip's "
                f"{SOURCE_ENTRY_PREFIX} entry holds, so no version is made; shorten it or move the file"
            )
            return error(PATH_TOO_LONG, path[:200], message, subject=path[:64])
    return None


def _segment_problem(path: str) -> str | None:
    for segment in path.split("/"):
        if _REFUSED.search(segment):
            return f"holds a character Windows refuses in {segment!r}"
        if segment.endswith((".", " ")):
            return f"has a segment, {segment!r}, that ends in a dot or a space"
        if segment.split(".", 1)[0].upper() in _DEVICES:
            return f"has a segment, {segment!r}, that is a Windows device name"
    return None


def case_clash(
    repo: pygit2.Repository, tree: pygit2.Oid, paths: Iterable[str], prefix: str
) -> Finding | None:
    """``save.path_not_portable`` for the first of ``paths``, the paths a save writes, that the version tree
    ``tree`` holds and that, or a folder along it, differs only in case from another entry of the same folder; None
    when there is none. ``prefix`` is the project folder's path in the tree, with its ``/``, or ``""``."""
    folded: dict[pygit2.Oid, dict[str, list[str]]] = {}
    root = repo[tree].peel(pygit2.Tree)
    for path in sorted(set(paths)):
        clash = _clash(root, path, folded)
        if clash is None:
            continue
        ours, other = clash
        message = (
            f"{ours} and {other} differ only in case, and the version would hold both, so a case-insensitive volume "
            "can't hold it and no version is made; commit or undo a rename that changes only case first"
        )
        where = ours[len(prefix) :] if prefix and ours.startswith(prefix) else "."
        return error(PATH_NOT_PORTABLE, where, message, subject=ours)
    return None


def _clash(
    root: pygit2.Tree, path: str, folded: dict[pygit2.Oid, dict[str, list[str]]]
) -> tuple[str, str] | None:
    """The first folder or file along ``path`` in ``root`` and an entry of its folder whose name differs from it
    only in case, as tree paths; None when ``path`` reaches no such entry. ``folded`` caches each folder's names by
    their case fold."""
    folder, done = root, ""
    for segment in path.split("/"):
        if segment not in folder:
            return None
        names = folded.get(folder.id)
        if names is None:
            names = folded[folder.id] = _folded(folder)
        other = next((name for name in names[segment.casefold()] if name != segment), None)
        if other is not None:
            return f"{done}{segment}", f"{done}{other}"
        entry = folder[segment]
        if not isinstance(entry, pygit2.Tree):
            return None
        folder, done = entry, f"{done}{segment}/"
    return None


def _folded(folder: pygit2.Tree) -> dict[str, list[str]]:
    names: dict[str, list[str]] = {}
    for entry in folder:
        name = str(entry.name)
        names.setdefault(name.casefold(), []).append(name)
    return names


@dataclass(frozen=True)
class VersionTree:
    """The version commit's tree, the objects written for it, and its worktree plan."""

    tree: pygit2.Oid
    written: tuple[pygit2.Oid, ...]
    plan: tuple[PlanPath, ...]


def version_tree(
    repo: pygit2.Repository,
    base: pygit2.Tree | None,
    captured: Captured,
    prefix: str,
    documents: Mapping[str, bytes],
) -> VersionTree:
    """The tree of C over ``base`` (H0's tree, or None when unborn): the captured paths, the generated
    ``documents`` by project-relative path under ``.benchhand/version/``, and ``.gitignore``. ``prefix`` is the
    project folder's path in the tree, with its ``/``, or ``""``."""
    index = pygit2.Index()
    if base is not None:
        index.read_tree(base)
    version_dir = f"{prefix}{VERSION_DIR}/"
    before = {str(entry.path): entry for entry in index if str(entry.path).startswith(version_dir)}
    for path in before:
        index.remove(path)
    for path, file in captured.files.items():
        _put(index, path, file)
    generated = {f"{prefix}{path}": repo.create_blob(data) for path, data in documents.items()}
    for path, oid in generated.items():
        index.add(pygit2.IndexEntry(path, oid, FileMode.BLOB))
    ignore = captured.files.get(f"{prefix}{GITIGNORE}")
    ignore_plan = _gitignore(repo, index, prefix, ignore)
    tree = index.write_tree(repo)
    written = (
        *generated.values(),
        *ignore_plan[1],
        *_trees(repo, tree, [*generated, *before, *captured.files, f"{prefix}{GITIGNORE}"]),
    )
    plan = (*ignore_plan[0], *_version_plan(prefix, before, generated))
    return VersionTree(tree, tuple(written), tuple(plan))


def _put(index: pygit2.Index, path: str, file: CapturedFile | None) -> None:
    if file is not None:
        index.add(pygit2.IndexEntry(path, file.oid, file.mode))
    elif path in index:
        index.remove(path)


def _gitignore(
    repo: pygit2.Repository, index: pygit2.Index, prefix: str, captured: CapturedFile | None
) -> tuple[list[PlanPath], list[pygit2.Oid]]:
    """Put ``.gitignore`` with the save's rules in ``index``; its plan entry and its new blob, when it changed."""
    if captured is not None and captured.mode not in _MODES:
        return [], []  # a link: left as it is
    existing = None if captured is None else repo[captured.oid].peel(pygit2.Blob).data
    goal = gitignore_bytes(existing)
    if existing == goal:
        return [], []
    mode = FileMode.BLOB if captured is None else captured.mode
    blob = repo.create_blob(goal)
    index.add(pygit2.IndexEntry(f"{prefix}{GITIGNORE}", blob, mode))
    kept = None if captured is None else _permissions(captured)
    entry = _plan_path(
        GITIGNORE, None if captured is None else captured.oid, blob, kept, kept or _MODES[mode]
    )
    return [entry], [blob]


def _permissions(captured: CapturedFile) -> int:
    """The mode a captured file has on disk: its permission bits as captured, or its git mode's."""
    return _MODES[captured.mode] if captured.permissions is None else captured.permissions


def _version_plan(
    prefix: str, before: Mapping[str, pygit2.IndexEntry], generated: Mapping[str, pygit2.Oid]
) -> list[PlanPath]:
    plan: list[PlanPath] = []
    for path in sorted({*before, *generated}):
        held, target = before.get(path), generated.get(path)
        if held is not None and held.mode == FileMode.COMMIT:
            continue  # a submodule: its commit is no blob a plan can write, and step 8 skips such a save
        expect = None if held is None else held.id
        if expect == target and held is not None and held.mode == FileMode.BLOB:
            continue
        expect_mode = None if held is None else _MODES.get(FileMode(held.mode), 0o644)
        plan.append(
            _plan_path(path[len(prefix) :], expect, target, expect_mode, None if target is None else 0o644)
        )
    return plan


def _plan_path(
    path: str,
    expect: pygit2.Oid | None,
    target: pygit2.Oid | None,
    expect_mode: int | None,
    target_mode: int | None,
) -> PlanPath:
    return PlanPath.model_validate(
        {
            "path": path,
            "expect": "absent" if expect is None else str(expect),
            "target": "absent" if target is None else str(target),
            "expect_mode": expect_mode,
            "target_mode": target_mode,
        }
    )


def _trees(repo: pygit2.Repository, root: pygit2.Oid, paths: Iterable[str]) -> list[pygit2.Oid]:
    """The root tree and every tree along ``paths`` in it: the trees the save wrote, for B1."""
    tree = repo[root].peel(pygit2.Tree)
    found = {root}
    for path in paths:
        parts = path.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            try:
                entry = tree["/".join(parts[:depth])]
            except KeyError:
                break
            found.add(entry.id)
    return sorted(found, key=str)
