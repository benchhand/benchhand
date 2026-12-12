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
  `flow/`, `jobs/` and `migrate-backups/` stay ignored under every choice.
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
  managed `.gitattributes`; neither is detected. A `.gitignore` or `.gitattributes` inside a snapshot
  outranks the managed rules too, and isn't detected either.
- The storage choice is the caller's: this module doesn't read `design/product.yaml`. `None` is the spec
  default for a record with no choice (data-model.md, FR-028); callers must propagate read and validation
  failures and never pass `None` for them.
- A failure to write, such as a full disk or a folder at a managed file's name, raises `OSError`. A failure
  before the rename leaves the file's old bytes; one in the folder sync after it leaves the new bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.product_schema import SealedBinaries

from benchhand_core.storage.atomic import sync_folder, write_atomic
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)
from benchhand_core.storage.layout import ProjectLayout

__all__ = [
    "GITATTRIBUTES",
    "GITIGNORE",
    "IGNORES_RESTORED",
    "BINARY_EXTENSIONS",
    "PATH_REFUSED",
    "IgnoresRefused",
    "IgnoresResult",
    "render_gitattributes",
    "render_gitignore",
    "restore_managed_files",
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


def _current(path: Path, cap: int) -> bytes | None:
    """The bytes of the managed file `path`, at most `cap` of them; None when it is absent, larger or not a
    regular file, each of which the restore replaces."""
    try:
        return read_regular(path, cap)
    except (FileNotFoundError, FileOverCapError, NotRegularFileError):
        return None


def _contained_machine(layout: ProjectLayout) -> Path | None:
    """The machine folder resolved inside the project, or None when it or either managed file resolves outside
    the project folder (FR-063)."""
    machine = layout.machine.relative_to(layout.root)
    try:
        for name in (GITIGNORE, GITATTRIBUTES):
            inside(layout.root, machine / name)
        return inside(layout.root, machine)
    except PathOutsideRootError:
        return None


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


def restore_managed_files(
    layout: ProjectLayout, choice: SealedBinaries | None = None
) -> IgnoresResult | IgnoresRefused:
    """Both managed files brought to the content rendered for `choice`: each is compared byte for byte and, on a
    difference or when absent, replaced atomically, and each replace is reported (FR-030). When `.benchhand` or
    either file resolves outside the project folder, nothing is written and the result is `IgnoresRefused`
    (FR-063). A write failure raises `OSError`."""
    machine = _contained_machine(layout)
    if machine is None:
        return IgnoresRefused(_refused())
    _make_machine(machine)
    restored: list[str] = []
    for name, wanted in (
        (GITIGNORE, render_gitignore(choice)),
        (GITATTRIBUTES, render_gitattributes(choice)),
    ):
        if _current(machine / name, len(wanted)) != wanted:
            write_atomic(machine / name, wanted)
            restored.append(name)
    return IgnoresResult(tuple(restored), tuple(_restored(name) for name in restored))
