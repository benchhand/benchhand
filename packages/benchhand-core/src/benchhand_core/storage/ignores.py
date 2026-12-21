# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two managed files of `.benchhand/`: `.gitignore` and `.gitattributes`, rendered from the storage choice,
compared byte for byte and rewritten atomically on a difference (spec 003, FR-015, FR-026 to FR-031, FR-063;
research R10; plan-review C2; ADR-0023 Decisions 3 and 4).

`render_gitignore` and `render_gitattributes` are pure. `restore_managed_files` resolves both files inside the
project folder first: when either resolves outside it, as it does when `.benchhand` is a link to another folder,
the restore is a `storage.path_refused` and nothing is written (FR-063). Otherwise each file that differs is
replaced with `storage.atomic.write_atomic`, and each restore is an `ignores.restored` finding (FR-030).

The rules, relative to `.benchhand/` (a `.gitignore` there governs only paths below it, so the user's top-level
`.gitignore` stays untouched and nothing in `design/` or `releases/` can be ignored, FR-026, FR-031):

- Everything is ignored (`/*`) except the two managed files and `sealed/`. Inside `sealed/` the folders, the
  text (`*.json`, `*.yaml`, `*.csv`, `*.md`) and every file of `sealed/versions/*/record/`, whatever its
  extension, are tracked; the record rule comes last, so a top-level `*.step` rule can't drop a supplier STEP
  from a record snapshot (FR-027, plan-review C2). Objects, staging, the database, `rules/`, `work/`, `logs/`,
  `exports/`, `flow/`, `jobs/` and `migrate-backups/` stay ignored under every choice.
- The generated binaries (FR-032) under `sealed/` follow the storage choice: ignored under `ignored`, tracked
  under `lfs` and `git` (FR-028).
- `sealed/**` is `linguist-generated -diff` and has every checkout conversion of gitattributes(5) switched off
  (`-text -eol -working-tree-encoding -ident -filter`), so no parent rule (an encoding, `ident` or LFS filter)
  changes a hashed byte. Under `lfs` the binaries then go through `filter=lfs diff=lfs merge=lfs -text`, and
  a later line takes the record snapshot back out of LFS (FR-029).

What this module does not guard against (ADR-0026: honest mistakes, crashes and ordinary concurrent edits):

- Another process of this user that edits a managed file between the comparison and the replace has its edit
  replaced; the next restore sees only the managed bytes.
- A managed file that is a link, a FIFO or read-only is replaced by a regular file through a rename, so a link's
  target is never written. A link that resolves inside the project is followed for the comparison (ADR-0026).
- The rules are matched by the user's git, not here. A user rule in a parent `.gitignore` is overridden below
  `.benchhand/` by design (R10); nothing here reads a `.gitignore` outside `.benchhand/`. A parent rule that
  ignores `.benchhand/` itself hides every managed exception, and `$GIT_DIR/info/attributes` outranks the
  managed `.gitattributes`. `check_tracking` asks git about the files a seal plans to write, under the managed
  files the seal will restore, and reports `ignores.shadowed` for one git ignores and `ignores.converted` for one
  git would convert at checkout (FR-071).
  A `.gitignore` or `.gitattributes` inside a snapshot outranks the managed rules too: the record's own, at any
  depth in `design/`, lands in `sealed/versions/<V>/record/` with the snapshot, so the check places each where the
  snapshot will put it (`record_rule_files`), under its canonical name: the project's file system looks each name
  up, so on a case-insensitive volume a `.GitIgnore` counts, as it does for git there. The rule files above the
  version are read by the same lookup; git reads `$GIT_DIR/info/exclude` itself. A rule file in a build output or
  a carried result isn't placed, nor is a record rule file that a record rule excludes. A record file that the
  record's own `.gitignore` excludes isn't part of the record (`record_ignored`, which git judges in an isolated
  scratch repository that holds only those rules): the snapshot leaves it out before the check, so only a rule
  from outside the record can shadow a snapshot file. A record document that a record rule excludes refuses, and
  so does a record whose paths differ only in case, which the scratch repository can't hold apart.
- The storage choice is the caller's: this module doesn't read `design/product.yaml`. `None` is the spec
  default for a record with no choice (data-model.md, FR-028); callers must propagate read and validation
  failures and never pass `None` for them.
- A failure to write, such as a full disk or a folder at a managed file's name, raises `OSError`. A failure
  before the rename leaves the file's old bytes; one in the folder sync after it leaves the new bytes.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.env.probe import ProbeLimits, ProbeOutcome, run_probe
from benchhand_core.record.documents import DESIGN, is_record_document
from benchhand_core.storage.atomic import sync_folder, write_atomic
from benchhand_core.storage.git import GIT_UNAVAILABLE, NOT_A_REPOSITORY, GitUnavailable, current_branch
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.objects import escaped

__all__ = [
    "GITATTRIBUTES",
    "GITIGNORE",
    "IGNORES_CONVERTED",
    "IGNORES_RESTORED",
    "IGNORES_SHADOWED",
    "BINARY_EXTENSIONS",
    "PATH_REFUSED",
    "IgnoresRefused",
    "IgnoresResult",
    "check_tracking",
    "contained_machine",
    "contained_managed",
    "managed_contents",
    "managed_reads",
    "read_managed",
    "record_ignored",
    "record_rule_files",
    "render_gitattributes",
    "render_gitignore",
    "restore_managed_files",
    "stale_managed_files",
]

IGNORES_RESTORED = "ignores.restored"
PATH_REFUSED = "storage.path_refused"  # spec 003, FR-063
GITIGNORE = ".gitignore"
GITATTRIBUTES = ".gitattributes"

# FR-032 names the generated binary outputs; no contract holds the list. It is fixed policy, not a setting.
BINARY_EXTENSIONS = ("step", "stl", "3mf", "glb", "png", "pdf", "svg", "FCStd")
_TEXT_EXTENSIONS = ("json", "yaml", "csv", "md")

# Every conversion git applies at checkout, from gitattributes(5): `text` and `eol` (newlines),
# `working-tree-encoding`, `ident` ($Id$ expansion) and `filter` (clean/smudge, such as LFS). A parent
# `.gitattributes` may set any of them, so each is unset on `sealed/**`.
_NO_CONVERSION = "-text -eol -working-tree-encoding -ident -filter"

_SUBJECT = "managed ignore file"
_MANAGED = "Managed by benchhand: edits are overwritten on the next setup or seal (spec 003, FR-026)."
_RECORD = "/sealed/versions/*/record/**"
_LFS = "filter=lfs merge=lfs -text"  # no `diff=lfs`: `sealed/**` keeps `-diff` (FR-029)
_OUTSIDE = "A managed file resolves outside the project folder, so neither managed file was written (FR-063)."


@dataclass(frozen=True)
class IgnoresResult:
    """Success: the managed files that were restored, by name, and an `ignores.restored` finding for each."""

    restored: tuple[str, ...]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class IgnoresRefused:
    """Failure: a managed file resolves outside the project folder, and nothing was written (FR-063). `finding`
    is the `storage.path_refused` error."""

    finding: Finding


def _tracked(choice: SealedBinaries | None) -> bool:
    """Whether the generated binaries are tracked: under `lfs` and `git`; an absent choice is `ignored`."""
    return choice in (SealedBinaries.lfs, SealedBinaries.git)


def render_gitignore(choice: SealedBinaries | None = None) -> bytes:
    """The managed `.gitignore` for `choice`, relative to `.benchhand/`. Order matters: the last match wins."""
    lines = [
        f"# {_MANAGED}",
        "/*",
        f"!/{GITIGNORE}",
        f"!/{GITATTRIBUTES}",
        "!/sealed/",
        "/sealed/**",
        "!/sealed/**/",
        *(f"!/sealed/**/*.{extension}" for extension in _TEXT_EXTENSIONS),
    ]
    if _tracked(choice):
        lines.extend(f"!/sealed/**/*.{extension}" for extension in BINARY_EXTENSIONS)
    lines.append(f"!{_RECORD}")  # last: every record snapshot file, whatever its extension (FR-027)
    return ("\n".join(lines) + "\n").encode()


def render_gitattributes(choice: SealedBinaries | None = None) -> bytes:
    """The managed `.gitattributes` for `choice`, relative to `.benchhand/`. Under `lfs` the record snapshot is
    taken back out of LFS by a later line (FR-029)."""
    lines = [f"# {_MANAGED}", f"sealed/** linguist-generated -diff {_NO_CONVERSION}"]
    if choice == SealedBinaries.lfs:
        lines.extend(f"sealed/**/*.{extension} {_LFS}" for extension in BINARY_EXTENSIONS)
        lines.append("sealed/versions/*/record/** -filter !merge -diff -text")
    return ("\n".join(lines) + "\n").encode()


def managed_contents(choice: SealedBinaries | None = None) -> tuple[tuple[str, bytes], ...]:
    """Each managed file, by name, with its content for `choice`, `.gitignore` first."""
    return ((GITIGNORE, render_gitignore(choice)), (GITATTRIBUTES, render_gitattributes(choice)))


def read_managed(path: Path, cap: int) -> bytes | None:
    """The bytes of the managed file `path`, at most `cap` of them; None when it is absent, larger or not a
    regular file, each of which the restore replaces. Any other failure raises `OSError`."""
    try:
        return read_regular(path, cap)
    except (FileNotFoundError, FileOverCapError, NotRegularFileError):
        return None


def contained_machine(layout: ProjectLayout) -> Path | IgnoresRefused:
    """The machine folder resolved inside the project, or `IgnoresRefused` when it or either managed file resolves
    outside the project folder (FR-063). The one containment check of the managed files: `stale_managed_files`,
    `restore_managed_files` and the seal's recovery plan each run it before they read a managed file. Nothing is
    read but the links on the way; a path that can't be resolved raises `OSError`."""
    machine = layout.machine.relative_to(layout.root)
    try:
        for name in (GITIGNORE, GITATTRIBUTES):
            inside(layout.root, machine / name)
        return inside(layout.root, machine)
    except PathOutsideRootError:
        return IgnoresRefused(_refused())


def _make_machine(machine: Path) -> None:
    """Create the machine folder when missing and sync its parent; the project folder itself is never made."""
    try:
        machine.mkdir()
    except FileExistsError:
        return
    sync_folder(machine.parent)


def _restored(name: str) -> Finding:
    return Finding.model_validate(
        {
            "code": IGNORES_RESTORED,
            "severity": Severity.info,
            "subject": _SUBJECT,
            "message": "A managed file differed from its managed content and was restored.",
            "path": f".benchhand/{name}",
        }
    )


def _refused() -> Finding:
    return Finding.model_validate(
        {
            "code": PATH_REFUSED,
            "severity": Severity.error,
            "subject": _SUBJECT,
            "message": _OUTSIDE,
            "path": ".benchhand",
        }
    )


def contained_managed(layout: ProjectLayout) -> dict[str, Path] | IgnoresRefused:
    """Each managed file by name, resolved inside the project folder: the one path it is read at, so a reader
    reports the file whose bytes it read (spec 003, FR-051). `IgnoresRefused` when either resolves outside the
    project folder (FR-063); a path that can't be resolved raises `OSError`."""
    machine = layout.machine.relative_to(layout.root)
    try:
        return {name: inside(layout.root, machine / name) for name in (GITIGNORE, GITATTRIBUTES)}
    except PathOutsideRootError:
        return IgnoresRefused(_refused())


def managed_reads(layout: ProjectLayout, seen: Mapping[Path, bytes]) -> dict[str, str]:
    """The managed files `seen`, each by the resolved path it was read at (`contained_managed`), as a
    project-relative path, with the sha256 of the bytes read there."""
    top = layout.root.resolve()
    return {path.relative_to(top).as_posix(): hashlib.sha256(data).hexdigest() for path, data in seen.items()}


def _stale(
    paths: Mapping[str, Path], choice: SealedBinaries | None, seen: dict[Path, bytes] | None = None
) -> list[tuple[str, bytes]]:
    """Each managed file, by name, that is absent or differs from its content for `choice`, with that content, read
    at its resolved path in `paths`. The bytes of each one read are added to `seen` by that path."""
    stale: list[tuple[str, bytes]] = []
    for name, text in managed_contents(choice):
        data = read_managed(paths[name], len(text))
        if data is not None and seen is not None:
            seen[paths[name]] = data
        if data != text:
            stale.append((name, text))
    return stale


def stale_managed_files(
    layout: ProjectLayout,
    choice: SealedBinaries | None = None,
    *,
    reads: Callable[[Mapping[str, str]], None] | None = None,
) -> tuple[str, ...] | IgnoresRefused:
    """The names of the managed files `restore_managed_files` would replace for `choice`, and nothing written. When a
    managed file resolves outside the project folder the result is `IgnoresRefused`, as it is for the restore.
    `reads` is handed each managed file the comparison read, by the project-relative path it resolves to and was
    read at, with the sha256 of its bytes (spec 003, FR-051); one that is absent, larger than its content or not a
    regular file gives no complete bytes, so it isn't named."""
    machine = contained_machine(layout)
    if isinstance(machine, IgnoresRefused):
        return machine
    paths = contained_managed(layout)
    if isinstance(paths, IgnoresRefused):
        return paths
    seen: dict[Path, bytes] = {}
    stale = tuple(name for name, _ in _stale(paths, choice, seen))
    if reads is not None:
        reads(managed_reads(layout, seen))
    return stale


def restore_managed_files(
    layout: ProjectLayout, choice: SealedBinaries | None = None, stale: Sequence[str] | None = None
) -> IgnoresResult | IgnoresRefused:
    """Both managed files brought to the content rendered for `choice`: each is compared byte for byte and, on a
    difference or when absent, replaced atomically, and each replace is reported (FR-030). `stale` names the files
    that a caller found to differ before it wrote anything, so none is read here; None compares them now. When
    `.benchhand` or either file resolves outside the project folder, nothing is written and the result is
    `IgnoresRefused` (FR-063). A write failure raises `OSError`."""
    machine = contained_machine(layout)
    if isinstance(machine, IgnoresRefused):
        return machine
    _make_machine(machine)
    contents = dict(managed_contents(choice))
    if stale is None:
        paths = contained_managed(layout)
        if isinstance(paths, IgnoresRefused):
            return paths
        stale = [name for name, _ in _stale(paths, choice)]
    names = list(stale)
    restored: list[str] = []
    for name in names:
        write_atomic(machine / name, contents[name])
        restored.append(name)
    return IgnoresResult(tuple(restored), tuple(_restored(name) for name in restored))


# --- the tracking check (FR-071) -------------------------------------------------------------------------------

IGNORES_SHADOWED = "ignores.shadowed"
IGNORES_CONVERTED = "ignores.converted"
RECORD_DOCUMENT_IGNORED = "ignores.record_document_ignored"
CASE_COLLISION = "ignores.case_collision"

# The checkout conversions of gitattributes(5) that change a hashed byte, as `git check-attr` names them.
_CONVERSIONS = ("text", "eol", "filter", "working-tree-encoding", "ident")
_NO_VALUE = frozenset({"unspecified", "unset"})
_BATCH = 100  # paths per git call, far below any argument-length limit
_TRACKING_TIMEOUT_SECONDS = 10
_TRACKING_OUTPUT_BYTES = 8 << 20  # check-attr names each path once per attribute
_IGNORED = 0  # `git check-ignore`: some path is ignored
_NONE_IGNORED = 1
_TRACKING_SUBJECT = "git tracking"
_EXCLUDES_FILE = "core.excludesFile"
_UNSET = 1  # `git config --get`: the setting isn't set
_RULE_FILE_CAP = 16 << 20  # bytes; a .gitignore or .gitattributes copied into the scratch tree


def _git_answer(
    root: Path,
    arguments: Sequence[str],
    environ: Mapping[str, str],
    codes: frozenset[int],
    *,
    stdin: bytes = b"",
) -> bytes:
    """Git's stdout for `arguments` in `root`, fed `stdin`, through the probe runner; `GitUnavailable` when it
    can't answer."""
    limits = ProbeLimits(_TRACKING_TIMEOUT_SECONDS, _TRACKING_OUTPUT_BYTES)
    try:
        result = run_probe(["git", "-C", str(root), *arguments], limits, dict(environ), stdin=stdin)
    except FileNotFoundError:
        raise GitUnavailable("git is not installed") from None
    except (OSError, RuntimeError):
        raise GitUnavailable("git could not be run") from None
    if result.outcome is ProbeOutcome.timeout:
        raise GitUnavailable(f"git did not answer within {_TRACKING_TIMEOUT_SECONDS} seconds")
    if result.outcome is ProbeOutcome.output or result.returncode not in codes:
        raise GitUnavailable(f"git check-ignore or check-attr failed with status {result.returncode}")
    return result.output


@dataclass(frozen=True)
class _ScratchGit:
    """Git run on the project's repository with a scratch work tree: `cwd` is the project's folder there, and
    `options` name the repository and the scratch tree."""

    cwd: Path
    options: tuple[str, ...]


def _repository(root: Path, environ: Mapping[str, str]) -> tuple[Path, Path]:
    """The top folder of the work tree that holds `root`, and its git folder, as git names them."""
    answer = _git_answer(
        root, ["rev-parse", "--show-toplevel", "--absolute-git-dir"], environ, frozenset({0})
    )
    lines = os.fsdecode(answer).split("\n")
    if len(lines) < 2 or not lines[0] or not lines[1]:
        raise GitUnavailable("git didn't name the repository's folders")
    top = Path(lines[0])
    if not root.is_relative_to(top):
        raise GitUnavailable("the project folder isn't inside its repository's work tree")
    return top, Path(lines[1])


def _excludes_setting(root: Path, top: Path, environ: Mapping[str, str]) -> tuple[str, ...]:
    """`-c core.excludesFile=<absolute>` when it is set, resolved against the real work tree, so the scratch tree
    doesn't move a relative one. A `core.attributesFile` needs none: the managed `.gitattributes` outranks it."""
    answer = _git_answer(root, ["config", "--path", "--get", _EXCLUDES_FILE], environ, frozenset({0, _UNSET}))
    value = os.fsdecode(answer).removesuffix("\n")
    return ("-c", f"{_EXCLUDES_FILE}={top / value}") if value else ()


def _rule_file(path: Path) -> bytes | None:
    """The bytes of a `.gitignore` or `.gitattributes`, None where there is none."""
    try:
        return read_regular(path, _RULE_FILE_CAP)
    except (FileNotFoundError, NotADirectoryError, NotRegularFileError):
        return None
    except OSError:
        raise GitUnavailable(f"the rule file {escaped(str(path))} can't be read") from None


def _same_file(one: Path, other: Path) -> bool:
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def _rule_files_among(
    layout: ProjectLayout, paths: Iterable[str], names: Sequence[str]
) -> dict[PurePosixPath, Path]:
    """The rule files among the record files `paths`, POSIX paths below `design/` as the walk names them: each file
    of one of the canonical `names`, or that the project's file system finds under one, keyed by its folder and
    canonical name, with the file it is read from. On a case-insensitive volume `.GitIgnore` is found as
    `.gitignore`, as git finds it there; on a case-sensitive one it is no rule file."""
    found: dict[PurePosixPath, Path] = {}
    for path in paths:
        relative = PurePosixPath(path)
        for name in names:
            source = layout.design / relative.parent / name
            if relative.name == name or (
                relative.name.lower() == name and _same_file(source, layout.design / relative)
            ):
                found[relative.parent / name] = source
    return found


def record_rule_files(layout: ProjectLayout, record: str, paths: Iterable[str]) -> dict[str, Path]:
    """The record's own `.gitignore` and `.gitattributes` that the snapshot will hold: each one among the kept record
    files `paths`, POSIX paths below `design/`, keyed by the project-relative path below the snapshot folder
    `record` that git will read it at, under its canonical name, with the file it is copied from. A rule file that a
    record rule excludes isn't in `paths`, so it is never placed."""
    found = _rule_files_among(layout, paths, (GITIGNORE, GITATTRIBUTES))
    return {(PurePosixPath(record) / key).as_posix(): source for key, source in found.items()}


_CHECK_IGNORE_VERBOSE = ("check-ignore", "--no-index", "--verbose", "--stdin", "-z")
_VERBOSE_FIELDS = 4  # `-z --verbose`: the rule's source, its line, its pattern and the path, each NUL-ended


def _left_out(
    scratch: Path, tree: str, paths: Sequence[str], options: Sequence[str], environ: Mapping[str, str]
) -> frozenset[str]:
    """The record files among `paths`, asked of git, with `options`, in the `scratch` repository as `<tree>/<path>`,
    whose deciding rule isn't negated and stands in a `.gitignore` below `scratch`/`tree`."""
    asked = b"".join(os.fsencode(f"{tree}/{path}") + b"\0" for path in paths)
    codes = frozenset({_IGNORED, _NONE_IGNORED})
    arguments = [*options, *_CHECK_IGNORE_VERBOSE]
    fields = _git_answer(scratch, arguments, _isolated(environ), codes, stdin=asked).split(b"\0")
    design = scratch / tree
    left_out: set[str] = set()
    for at in range(0, len(fields) - _VERBOSE_FIELDS + 1, _VERBOSE_FIELDS):
        source, _, pattern, path = fields[at : at + _VERBOSE_FIELDS]
        rule_file = scratch / os.fsdecode(source)
        if (
            not pattern.startswith(b"!")
            and rule_file.name == GITIGNORE
            and rule_file.parent.is_relative_to(design)
        ):
            left_out.add(os.fsdecode(path).removeprefix(f"{tree}/"))
    return frozenset(left_out)


_ISOLATED_GIT = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _isolated(environ: Mapping[str, str]) -> dict[str, str]:
    """`environ` without git's own variables, which can name another repository, and with no user or system git
    settings, so a scratch repository holds only the rules copied into it."""
    kept = {name: value for name, value in environ.items() if not name.startswith("GIT_")}
    return {**kept, **_ISOLATED_GIT}


def _ignores_case(folder: Path) -> bool:
    """Whether the file system of `folder` finds it by its name in the other case."""
    flipped = folder.with_name(folder.name.swapcase())
    return flipped.name != folder.name and _same_file(folder, flipped)


def _layers(paths: Iterable[str]) -> Iterator[list[str]]:
    """`paths` in groups, deepest first, in which no path is a folder above another: in a scratch tree that holds only
    rule files, git then finds each asked path as a file, as a build input or a walked file was, never as a folder."""
    remaining = sorted(set(paths))
    while remaining:
        folders = {parent.as_posix() for path in remaining for parent in PurePosixPath(path).parents}
        yield [path for path in remaining if path not in folders]
        remaining = [path for path in remaining if path in folders]


def _judge_layer(
    layout: ProjectLayout,
    layer: Sequence[str],
    rules: Mapping[PurePosixPath, Path],
    environ: Mapping[str, str],
) -> frozenset[str]:
    """The record-ignored files of `layer`, judged in an isolated scratch repository that holds the record's own
    `.gitignore` files `rules`, but those at or below a path of `layer`, which can't judge it."""
    tree = layout.design.relative_to(layout.root).as_posix()
    leaves = {PurePosixPath(path) for path in layer}
    with tempfile.TemporaryDirectory(prefix="benchhand-record-ignored-") as folder:
        scratch = Path(folder).resolve()
        _git_answer(scratch, ("init", "-q", "--template="), _isolated(environ), frozenset({0}))
        for key, source in rules.items():
            data = None if leaves & {key.parent, *key.parent.parents} else _rule_file(source)
            if data is not None:
                (scratch / tree / key.parent).mkdir(parents=True, exist_ok=True)
                (scratch / tree / key).write_bytes(data)
        case = "true" if _ignores_case(layout.design) else "false"
        options = ("-c", f"core.ignorecase={case}", "-c", f"{_EXCLUDES_FILE}={os.devnull}")
        return _left_out(scratch, tree, layer, options, environ)


def _record_ignored(
    layout: ProjectLayout, walked: Sequence[str], staged: Iterable[str], environ: Mapping[str, str]
) -> frozenset[str]:
    rules = _rule_files_among(layout, walked, (GITIGNORE,))
    left_out: set[str] = set()
    for layer in _layers([*walked, *staged]):
        left_out |= _judge_layer(layout, layer, rules, environ)
    return frozenset(left_out)


def _documents_ignored(left_out: frozenset[str]) -> Finding | None:
    documents_left_out = sorted(path for path in left_out if is_record_document(f"{DESIGN}/{path}"))
    if not documents_left_out:
        return None
    return _tracking_finding(
        RECORD_DOCUMENT_IGNORED,
        "The record's own ignore rules exclude record documents that the record reader opens",
        [f"{DESIGN}/{path}" for path in documents_left_out],
        "Remove the rule that excludes them from the .gitignore inside design/, then try again.",
    )


def _case_collision(walked: Sequence[str], staged: Iterable[str]) -> Finding | None:
    """`ignores.case_collision` naming one of two record paths, among the walked files, the build inputs `staged`
    and every folder above one, that differ in spelling but are equal casefolded; None when no two are. A scratch
    repository on a case-insensitive volume would hold them as one, so the record isn't judged."""
    paths = {*walked, *staged}
    folders = {folder.as_posix() for path in paths for folder in PurePosixPath(path).parents}
    spellings: dict[str, str] = {}
    for judged in sorted(paths | folders):
        first = spellings.setdefault(judged.casefold(), judged)
        if first != judged:
            return _tracking_finding(
                CASE_COLLISION,
                "Two record paths differ only in case, so their ignore rules can't be judged apart",
                [f"{DESIGN}/{judged}"],
                "Rename one of the two paths inside design/ so that they differ in more than case, then try again.",
            )
    return None


def record_ignored(
    layout: ProjectLayout,
    walked: Sequence[str],
    *,
    staged: Iterable[str] = (),
    environ: Mapping[str, str] = os.environ,
) -> frozenset[str] | Finding:
    """The record files among `walked`, the record walk's POSIX paths below `design/`, and the build inputs `staged`,
    that the record's own ignore rules exclude: those whose deciding rule, as `git check-ignore --no-index
    --verbose` names it, is a pattern that isn't negated, in a `.gitignore` inside `design/`. Such a file isn't part
    of the record: the seal's snapshot, its record-changed comparisons and setup's tracking check leave it out. In
    and outside git alike, git judges the record's own `.gitignore` files alone, found among `walked` and copied
    into an isolated scratch repository, so the same record gives the same snapshot (FR-017); a rule from outside
    the record is `check_tracking`'s to refuse (FR-071). Each path is judged as a file, whatever stands at it now.
    A record document the reader opens (`documents.is_record_document`) is never left out: one that a record rule
    excludes is the `ignores.record_document_ignored` finding. Two of the paths judged, the folders above them
    included, that are equal casefolded are the `ignores.case_collision` finding, in either mode and whatever the
    file system: none is judged. A git that can't answer is the
    `version.git_unavailable` finding."""
    staged = tuple(staged)
    collision = _case_collision(walked, staged)
    if collision is not None:
        return collision
    try:
        left_out = _record_ignored(layout, walked, staged, environ)
    except GitUnavailable as unavailable:
        return _git_unavailable_finding(unavailable.reason)
    return _documents_ignored(left_out) or left_out


def _rule_folders(layout: ProjectLayout, root: Path, top: Path) -> tuple[Path, list[Path]]:
    """The folder of the managed files, and each folder whose rule files judge a planned file: from the repository's
    top down to the project's folder, then `.benchhand/`, `sealed/` and `sealed/versions/`."""
    parts = root.relative_to(top).parts
    machine = root / layout.machine.relative_to(layout.root)
    versions = root / layout.sealed(BundleKind.versions).relative_to(layout.root)
    folders = [top.joinpath(*parts[:depth]) for depth in range(len(parts) + 1)]
    return machine, [*folders, machine, versions.parent, versions]


@dataclass(frozen=True)
class _Mirror:
    """Where the scratch tree stands: the project's folder, its repository's top and the scratch folder."""

    root: Path
    top: Path
    scratch: Path


def _place(mirror: _Mirror, placed: Mapping[str, Path]) -> None:
    """Copy each rule file a seal will write, keyed by its project-relative path, to that path in the mirror."""
    project = mirror.scratch / mirror.root.relative_to(mirror.top)
    for destination, source in placed.items():
        data = _rule_file(source)
        if data is not None:
            target = project / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def _would_be_tree(
    layout: ProjectLayout, mirror_at: _Mirror, choice: SealedBinaries | None, placed: Mapping[str, Path]
) -> Path:
    """Mirror into the scratch folder the rule files that will judge the planned files once the seal restores the
    managed files and writes the version: the managed ones as rendered for `choice`, the others above the version
    copied as they stand, and each one of `placed` where the seal will write it. Returns the project's folder in the
    mirror."""
    root, top, scratch = mirror_at.root, mirror_at.top, mirror_at.scratch
    managed = {GITIGNORE: render_gitignore(choice), GITATTRIBUTES: render_gitattributes(choice)}
    machine, folders = _rule_folders(layout, root, top)
    for folder in folders:
        mirror = scratch / folder.relative_to(top)
        mirror.mkdir(parents=True, exist_ok=True)
        for name, rendered in managed.items():
            data = rendered if folder == machine else _rule_file(folder / name)
            if data is not None:
                (mirror / name).write_bytes(data)
    _place(mirror_at, placed)
    return scratch / root.relative_to(top)


def _batches(paths: Sequence[str]) -> Iterator[Sequence[str]]:
    for start in range(0, len(paths), _BATCH):
        yield paths[start : start + _BATCH]


def _shadowed(git: _ScratchGit, paths: Sequence[str], environ: Mapping[str, str]) -> list[str]:
    """The paths, as git prints them, that `git check-ignore --no-index` reports ignored."""
    ignored: list[str] = []
    for batch in _batches(paths):
        arguments = [*git.options, "check-ignore", "--no-index", "--", *batch]
        output = _git_answer(git.cwd, arguments, environ, frozenset({_IGNORED, _NONE_IGNORED}))
        ignored += output.decode("utf-8", "replace").splitlines()
    return ignored


def _converted(
    git: _ScratchGit, paths: Sequence[str], environ: Mapping[str, str], allowed: Mapping[str, frozenset[str]]
) -> list[str]:
    """Each `path (attribute=value)` for a conversion that `git check-attr` reports on `paths`. `allowed` maps a
    path to the `attribute=value` pairs its storage choice sets on purpose, such as `filter=lfs`."""
    found: list[str] = []
    for batch in _batches(paths):
        arguments = [*git.options, "check-attr", "-z", *_CONVERSIONS, "--", *batch]
        fields = _git_answer(git.cwd, arguments, environ, frozenset({0}))
        parts = fields.decode("utf-8", "replace").split("\0")
        for path, name, value in zip(parts[0::3], parts[1::3], parts[2::3], strict=False):
            setting = f"{name}={value}"
            if value not in _NO_VALUE and setting not in allowed.get(path, frozenset()):
                found.append(f"{path} ({setting})")
    return found


def _tracking_finding(code: str, what: str, items: list[str], action: str) -> Finding:
    shown = ", ".join(escaped(item) for item in items[:5])
    more = f" and {len(items) - 5} more" if len(items) > 5 else ""
    return Finding.model_validate(
        {
            "code": code,
            "severity": Severity.error,
            "subject": _TRACKING_SUBJECT,
            "message": f"{what}: {shown}{more}. Nothing was written.",
            "action": action,
        }
    )


def _git_unavailable_finding(reason: str) -> Finding:
    return Finding.model_validate(
        {
            "code": GIT_UNAVAILABLE,
            "severity": Severity.error,
            "subject": _TRACKING_SUBJECT,
            "message": f"Git can't say how it would track the version, as {reason}, so nothing was written.",
            "action": "Install git, or fix the repository so that `git check-ignore` works, then try again.",
        }
    )


def check_tracking(  # noqa: PLR0913 - the planned files and their rules; `placed` and `environ` keyword-only
    layout: ProjectLayout,
    paths: Sequence[str],
    binaries: Sequence[str] = (),
    choice: SealedBinaries | None = None,
    *,
    placed: Mapping[str, Path] | None = None,
    environ: Mapping[str, str] = os.environ,
) -> tuple[Finding, ...]:
    """Whether git would track the planned files as written (FR-071): `paths`, project-relative text and record
    files, and `binaries`, the generated binaries, judged only when `choice` tracks them. A path that
    `git check-ignore` reports ignored despite the managed exceptions is `ignores.shadowed`; a checkout conversion
    `git check-attr` reports on one, as `$GIT_DIR/info/attributes` can set, is `ignores.converted` (under `lfs` a
    binary's `filter=lfs` is the choice's own). A git that can't answer is `version.git_unavailable`. Outside git
    there is nothing to check. Git judges the rules that will stand once the seal restores the managed files: it
    runs on the project's repository with a scratch work tree outside the project, which holds the managed files as
    rendered for `choice` and a copy of every other `.gitignore` and `.gitattributes` from the repository's top down
    to `sealed/versions/`. `placed` maps each rule file the version will hold, by its project-relative path, to the
    file it is copied from, such as the record's own `.gitignore` (`record_rule_files`); each is placed there in the
    scratch tree. A record file that a record rule excludes isn't part of the record, so callers leave it out of
    `paths` first (`record_ignored`). The repository's `info/exclude`, `info/attributes` and the user's git
    settings apply as
    they are, a relative `core.excludesFile` resolved against the real work tree. Nothing is written to the
    project."""
    try:
        if current_branch(layout.root, environ=environ) is NOT_A_REPOSITORY:
            return ()
        root = layout.root.resolve(strict=True)
        top, git_dir = _repository(root, environ)
        settings = _excludes_setting(root, top, environ)
        tracked = [*paths, *binaries] if _tracked(choice) else list(paths)
        allowed = dict.fromkeys(binaries, frozenset({"filter=lfs"})) if choice is SealedBinaries.lfs else {}
        with tempfile.TemporaryDirectory(prefix="benchhand-tracking-") as folder:
            scratch = Path(folder).resolve()
            cwd = _would_be_tree(layout, _Mirror(root, top, scratch), choice, placed or {})
            options = (*settings, "--git-dir", str(git_dir), "--work-tree", str(scratch))
            git = _ScratchGit(cwd, options)
            shadowed = _shadowed(git, tracked, environ)
            converted = _converted(git, tracked, environ, allowed)
    except GitUnavailable as unavailable:
        return (_git_unavailable_finding(unavailable.reason),)
    findings: list[Finding] = []
    if shadowed:
        findings.append(
            _tracking_finding(
                IGNORES_SHADOWED,
                "Git ignores files the version would track, despite the managed exceptions",
                shadowed,
                "Remove the rule that ignores them (a .gitignore above .benchhand/, "
                ".git/info/exclude or core.excludesFile), run setup to restore the managed files, then try again.",
            )
        )
    if converted:
        findings.append(
            _tracking_finding(
                IGNORES_CONVERTED,
                "Git would convert files the version would track at checkout",
                converted,
                "Remove the attribute (from .git/info/attributes, a .gitattributes in design/ or one below .benchhand/), "
                "run setup to restore the managed files, then try again.",
            )
        )
    return tuple(findings)
