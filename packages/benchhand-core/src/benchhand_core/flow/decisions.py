# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision writer seam (spec 001, FR-018, research R8) and the decision update (spec 012, FR-013, bead
`bhn-uoi`).

A `DecisionWriter` renders a decision the write boundary has given its id: the decision file's path and
text. It reads no file. The boundary owns every check against the live record: it refuses an id a decision
file already holds with `flow.write.conflict`, naming the file, both before and after it renders. It puts the
text into its commit and writes it, so the commit, not the writer, decides which call gets an id. The engine's
argument takes the writer: the flow engine's is `FlowDecisionWriter` (spec 012, AP-1).

`update_decision` changes a decision that exists: its title, its status, and its slug, and, for a rewrite, its body
and its other front-matter fields (spec 012, FR-014, bead `bhn-pl62`). It is one write boundary
session, so one record transaction under the project lock. A title change takes the slug of the new title unless
the update names one; a slug that changes renames the file, and every Markdown link to the old file name in the
project's `design/` documents is rewritten to the new one, in that same transaction. Only a relative link that
resolves, from its own document, to the old decision file is rewritten; a link with a scheme or a host, an
absolute link, and a link to a same-named file elsewhere stay. Links in code spans and fenced blocks are left
alone (research R7). A rename touches only these files: the decision's own file, the `.md` and `.yaml` files
of `design/` that are not links, and the decision index, which the boundary regenerates. It never touches
`design/verification.csv`, `bom.csv` or any other `.csv`: an evidence cell there names a file by its path, not
by a Markdown link, so a cell that names the old file is left, and validate reports it as a file that is gone.
The decision keeps its id, so a citation by id needs no rewrite. The call then reads the
decision back from disk. A refused update changes nothing; an update committed but not verified by the read-back
says so (`flow.decision.read_back`).

The boundary regenerates `design/decisions/index.md` in the same transaction (`flow.decision_index`, spec 012,
FR-008), so the index cites the new file name; the link rewrite of an index that exists is overridden by it.
"""

from __future__ import annotations

import bisect
import os
import posixpath
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Protocol

from benchhand_contracts import Finding

from benchhand_core.flow.boundary import (
    FileReader,
    JournalRefusedError,
    SnapshotReadError,
    WriteBoundary,
    WriteSession,
)
from benchhand_core.flow.files import FlowFileError, ProjectAnchor, decision_files, read_confined, root_path
from benchhand_core.flow.findings import CONFLICT, MIGRATED_GATE, READ_BACK, UNKNOWN_DECISION
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError, WorkLimit
from benchhand_core.record.finding import error
from benchhand_core.record.formats import join_front_matter
from benchhand_core.record.model import Decision, as_json
from benchhand_core.record.store import (
    DECISION_FILE,
    RecordTargetExistsError,
    decision_from_text,
    decoded_text,
    render_new_decision,
    unreadable,
)

MAX_LINKED_FILES = WorkLimit("record.link_files", 2000, "files")
"""The most `.md` and `.yaml` files of `design/` that one update reads for links to rewrite."""
MAX_LINKED_BYTES = WorkLimit("record.link_bytes", 64 * 1024 * 1024, "bytes")
"""The most bytes of files one update reads for links to rewrite, in all."""
MAX_SLUG = 100  # characters of a slug taken from a title, so a file name stays short
_LINKED_SUFFIXES = (".md", ".yaml")
_UNKNOWN = "no decision file holds this id"
_NO_SLUG = "the title has no letter or digit a file name can take; name the slug"
_SELF_OR_MISSING = "superseded_by names the decision itself or one no readable decision file holds"
_SLUG_TOO_LONG = "the slug is past the length a file name takes here; name a shorter one"
_TAKEN_NAME = "a file or folder already stands at the decision's new name, so the update writes nothing"
_VANISHED = "the decision file was moved or removed after the call listed it"
_READ_BACK = "the update was committed, but the decision file read back differs from what it wrote"
_REFUSED_UPDATE = "the decision update was refused"
_OWN_FIELDS = frozenset({"id", "title", "status", "superseded_by", "slug"})  # set by their own update field
# The message of each refusal code an update takes from the record store or its transaction, fixed so that a
# finding never quotes the rejected value or a file name made from it (spec 005, FR-082); a code not here gets
# `_REFUSED_UPDATE`.
_FIXED_MESSAGES = {
    MIGRATED_GATE: "only record migrate writes a migrated_gate trace, so an update keeps it as the file has it",
    "record.schema": "a field of the decision doesn't match its contract",
    "record.unreadable": "the decision file can't be read",
    "record.version_unsupported": "the decision's record_version isn't supported",
    "record.too_large": "a file of the update is past the record's size limit",
    "decision.file_name": "a decision file is named DR-###-<slug>.md, the slug lowercase words joined by -",
    "decision.id_mismatch": "the front matter id doesn't match the file name",
    "decision.reference": _SELF_OR_MISSING,
    "record.transaction_too_large": "the update's journal would pass the record's fixed cap, so nothing was written",
    "record.commit_unconfirmed": "the update is in place, but its commit isn't known to be on disk; check the record",
    "record.path_refused": "a file of the update can't be written where it is: it is a link, or another file has its name",
}
_DUPLICATE = "decision.duplicate"
_LIMIT_CODES = ("record.too_large",)  # the findings that keep their `subject`, the name of the work limit


class DecisionWriter(Protocol):
    def render(self, decision: Decision) -> tuple[str, str]:
        """The project-relative path and the text of `decision`'s new file."""
        ...

    def render_update(self, decision: Decision) -> tuple[str, str]:
        """The project-relative path and the text of the file that replaces an existing decision's, which keeps
        its id. A rule that only a new decision meets is not applied: a decision written before it still updates."""
        ...


@dataclass(frozen=True)
class RecordStoreDecisionWriter:
    """The Phase 2 default: the record store's rendering of a new decision file, which checks the front matter
    and the file name and reads no file.

    `FlowDecisionWriter` (`flow.decision_writer`) is the flow engine's writer: it adds the rules of a new gate
    decision (spec 012, FR-015, FR-032)."""

    def render(self, decision: Decision) -> tuple[str, str]:
        return render_new_decision(decision)

    def render_update(self, decision: Decision) -> tuple[str, str]:
        return self.render(decision)


# --- the update ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DecisionUpdate:
    """What changes in the decision `decision_id`; a field left None stays. A new `title` also gives the slug of
    the file name (`slug_of`) unless `slug` names one. `status` is a status value of the decision's own kind,
    and a status of `superseded` takes the decisions that replace it in `superseded_by`, which any other status
    drops.

    A rewrite of the decision (spec 012, FR-014) gives its new Markdown `body`, and sets each front-matter key of
    `fields` to its value, or removes the key its value is None for; the decision keeps its id and its number.
    The keys that have their own field here, `id`, `title`, `status`, `superseded_by` and `slug`, are refused in
    `fields` with `record.schema`."""

    decision_id: str
    title: str | None = None
    status: str | None = None
    superseded_by: tuple[str, ...] | None = None
    slug: str | None = None
    body: str | None = None
    fields: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        # Keep a read-only copy of `fields`: the reserved-key check and the write both read this one snapshot, so
        # a caller that changes its own mapping later changes neither.
        if self.fields is not None:
            object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


@dataclass(frozen=True)
class UpdateOutcome:
    """The decision as read back from disk after the update, or None with the findings that refused it, in
    which case nothing was written. With a `flow.decision.read_back` finding, `decision` is instead the decision
    as the update wrote it: the update was committed, and the read-back could not confirm it, since an editor
    saved the file or removed the old one meanwhile. `rewritten` is the project path of each other file whose
    links to the old file name were rewritten."""

    decision: Decision | None
    findings: tuple[Finding, ...] = ()
    rewritten: tuple[str, ...] = ()


def slug_of(title: str) -> str:
    """The file-name slug of `title`: its ASCII letters and digits in lower case, as words joined by `-`, at
    most `MAX_SLUG` characters and ending at a whole word. A title with none gives RecordError."""
    slug = "-".join(re.findall(r"[a-z0-9]+", title.lower()))
    if len(slug) > MAX_SLUG:
        slug = slug[: MAX_SLUG + 1].rpartition("-")[0] or slug[:MAX_SLUG]
    if not slug:
        raise RecordError(documents.DECISIONS_DIR, _NO_SLUG, code="decision.file_name")
    return slug


_QUOTE_MARKER = re.compile(r" {0,3}>[ \t]?")
_FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r" {0,3}(`+|~+)[ \t]*\r?\n?")
_BACKTICK_RUN = re.compile(r"`+")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
_INLINE_LINK = re.compile(r"(?P<lead>\]\(\s*<?)(?P<path>[^()\s<>#?]*)(?=[#?)>\s])")
_LINK_DEFINITION = re.compile(
    r"^(?P<lead> {0,3}\[[^\]\n]+\]:\s*<?)(?P<path>[^\s<>#?]*)(?=[#?>\s]|$)", re.MULTILINE
)


def rewrite_links(text: str, citing_path: str, old_path: str, new_path: str) -> str:
    """`text`, the content of the project file `citing_path`, with each Markdown link to the file `old_path`
    pointing at `new_path`, which is in the same folder: an inline link `[x](path/old.md)` and a reference
    definition `[x]: path/old.md`. Its folder form and its `#fragment` are kept. Only a relative link that resolves
    from the folder of `citing_path` to `old_path` changes; a link with a scheme or a host, an absolute link, and
    one to a file of another folder with the same name stay. Text in a code span or a fenced block is left alone.
    A fenced block ends at a line of the opening fence's character, at least as long as the opening one; the
    fence lines of a block quote are read after their `>` markers. A code span may cross a line break but not a
    blank line, and the destination of a reference definition may follow its label on the next line; a block
    quote's `>` markers are not read there, so a definition split across quoted lines stays as it is."""
    rewrite = _link_rewriter(citing_path, old_path, PurePosixPath(new_path).name)
    fence: tuple[str, int] | None = None  # the open fence and the block-quote depth it opened at
    lines: list[str] = []
    paragraph: list[
        str
    ] = []  # the lines of the open paragraph, read together so a code span can cross a line

    def flush() -> None:
        if paragraph:
            lines.append(_outside_code_spans("".join(paragraph), rewrite))
            paragraph.clear()

    for line in text.splitlines(keepends=True):
        depth, inner = _unquoted(line)
        if fence is not None and depth < fence[1]:
            fence = None  # the block quote the fence opened in has ended, and the fence with it
        if fence is not None:
            if _closes(fence[0], _unquoted(line, fence[1])[1]):
                fence = None
            lines.append(line)
        elif opening := _FENCE_OPEN.match(inner):
            flush()
            fence = (opening[1], depth)
            lines.append(line)
        elif inner.strip():
            paragraph.append(line)
        else:
            flush()  # a blank line ends a paragraph, and a code span with it
            lines.append(line)
    flush()
    return "".join(lines)


def _unquoted(line: str, most: int | None = None) -> tuple[int, str]:
    """The block-quote depth of `line`, counting at most `most` markers, and the line after them."""
    depth = position = 0
    while most is None or depth < most:
        marker = _QUOTE_MARKER.match(line, position)
        if marker is None:
            break
        position = marker.end()
        depth += 1
    return depth, line[position:]


def _closes(fence: str, line: str) -> bool:
    closing = _FENCE_CLOSE.fullmatch(line)
    return closing is not None and closing[1][0] == fence[0] and len(closing[1]) >= len(fence)


def _link_rewriter(citing_path: str, old_path: str, new_name: str) -> Callable[[str], str]:
    folder = posixpath.dirname(citing_path)
    old_name = PurePosixPath(old_path).name

    def swap(found: re.Match[str]) -> str:
        target = found["path"]
        local = not (target.startswith("/") or _SCHEME.match(target))
        named = target.rpartition("/")[2] == old_name  # `old.md/` names a folder, not the file
        if local and named and posixpath.normpath(posixpath.join(folder, target)) == old_path:
            return found["lead"] + target[: -len(old_name)] + new_name
        return found[0]

    return lambda piece: _LINK_DEFINITION.sub(swap, _INLINE_LINK.sub(swap, piece))


def _outside_code_spans(line: str, rewrite: Callable[[str], str]) -> str:
    pieces = []
    last = 0
    for start, end in _code_spans(line):
        pieces.extend((rewrite(line[last:start]), line[start:end]))
        last = end
    pieces.append(rewrite(line[last:]))
    return "".join(pieces)


def _code_spans(line: str) -> list[tuple[int, int]]:
    """The code spans of `line` as (start, end): a run of backticks, not escaped by a backslash, up to the next run
    of exactly its length. Each run is found once and each closer by a look-up, so a line of many runs with no
    closers costs O(n log n), not one scan of the line per run."""
    runs = [(run.start(), run.end()) for run in _BACKTICK_RUN.finditer(line)]
    by_length: dict[int, list[int]] = {}
    for index, (start, end) in enumerate(runs):
        by_length.setdefault(end - start, []).append(index)
    spans = []
    index = 0
    while index < len(runs):
        start, end = runs[index]
        if _escaped(line, start):  # `\`` is a literal backtick; the rest of the run may still open a span
            start += 1
        closer = _next_run(by_length.get(end - start, []), index) if end > start else None
        if closer is None:
            index += 1
            continue
        spans.append((start, runs[closer][1]))
        index = closer + 1
    return spans


def _escaped(line: str, at: int) -> bool:
    """Whether the character at `at` follows an odd number of backslashes."""
    before = at
    while before > 0 and line[before - 1] == "\\":
        before -= 1
    return (at - before) % 2 == 1


def _next_run(indexes: list[int], after: int) -> int | None:
    """The first run index in the sorted `indexes` past `after`."""
    found = bisect.bisect_right(indexes, after)
    return indexes[found] if found < len(indexes) else None


def _linked_files(at: ProjectAnchor) -> list[str]:
    """The project path of each `.md` and `.yaml` file under `design/`, in order; a link or a folder that is a
    link is no file of the record's."""
    top = root_path(at)
    found: list[str] = []
    for folder, folders, names in os.walk(top / documents.DESIGN):
        folders.sort()
        for name in sorted(names):
            file = Path(folder) / name
            if name.endswith(_LINKED_SUFFIXES) and not file.is_symlink():
                found.append(file.relative_to(top).as_posix())
        if len(found) > MAX_LINKED_FILES.value:
            raise RecordTooLargeError(documents.DESIGN, MAX_LINKED_FILES)
    return found


def _decision_paths(files: Mapping[str, bytes | None]) -> dict[str, list[str]]:
    """The decision files among `files`, by the id in each file name."""
    held: dict[str, list[str]] = {}
    for path in files:
        match = DECISION_FILE.fullmatch(PurePosixPath(path).name)
        if match is not None and PurePosixPath(path).parent.as_posix() == documents.DECISIONS_DIR:
            held.setdefault(match["id"], []).append(path)
    return held


def _new_slug(current_slug: str, update: DecisionUpdate) -> str:
    if update.slug is not None:
        if len(update.slug) > MAX_SLUG:
            raise RecordError(documents.DECISIONS_DIR, _SLUG_TOO_LONG, code="decision.file_name")
        return update.slug
    return slug_of(update.title) if update.title is not None else current_slug


def _data_of(current: Decision, update: DecisionUpdate) -> dict[str, object]:
    data = as_json(current.front)
    for key, value in (update.fields or {}).items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    if update.title is not None:
        data["title"] = update.title
    if update.status is not None:
        data["status"] = update.status
        if update.status != "superseded":
            data.pop("superseded_by", None)
    if update.superseded_by is not None:
        data["superseded_by"] = list(update.superseded_by)
    return data


def _check_replacements(current: Decision, update: DecisionUpdate, known: set[str]) -> None:
    """A `superseded_by` in `update` names only other decisions that the snapshot holds in a readable file
    (spec 012, FR-013). The replacements a decision already names are not read again."""
    if update.superseded_by is None:
        return
    if any(ref == current.id or ref not in known for ref in update.superseded_by):
        raise RecordError(
            documents.decision_path(current.file_name), _SELF_OR_MISSING, code="decision.reference"
        )


def _updated(current: Decision, update: DecisionUpdate, known: set[str]) -> Decision:
    """`current` with `update` applied, checked as a read of its new file checks it, with its body's links to its
    own old file name rewritten when the slug changes. `known` is the id of each replacement the update names that
    the snapshot holds in a readable decision file."""
    data = _data_of(current, update)
    slug = _new_slug(current.slug, update)
    body = current.body if update.body is None else update.body
    if slug != current.slug:
        old_path = documents.decision_path(current.file_name)
        body = rewrite_links(body, old_path, old_path, documents.decision_path(f"{current.id}-{slug}.md"))
    updated = decision_from_text(f"{current.id}-{slug}.md", join_front_matter(data, body))
    _check_replacements(current, update, known)
    return updated


def _rewrites(files: Mapping[str, bytes | None], old_path: str, new_path: str) -> dict[str, str]:
    """The new text of each file but the decision file `old_path` whose links to it change to `new_path`; one that
    isn't UTF-8 has none."""
    found: dict[str, str] = {}
    for path, data in files.items():
        if path == old_path or data is None:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        rewritten = rewrite_links(text, path, old_path, new_path)
        if rewritten != text:
            found[path] = rewritten
    return found


def _reads(path: str, data: bytes) -> bool:
    try:
        decision_from_text(PurePosixPath(path).name, decoded_text(path, data))
    except RecordError:
        return False
    return True


def _readable_replacements(
    files: Mapping[str, bytes | None], held: Mapping[str, list[str]], update: DecisionUpdate
) -> set[str]:
    """The id of each decision `update` names as a replacement that one file of the snapshot holds and that reads."""
    known: set[str] = set()
    for ref in update.superseded_by or ():
        paths = held.get(ref, [])
        data = files.get(paths[0]) if len(paths) == 1 else None
        if data is not None and _reads(paths[0], data):
            known.add(ref)
    return known


def _read_back(boundary: WriteBoundary, written: Decision, old_path: str) -> Decision | None:
    """The decision as its file reads now when it equals `written` and the old file name is gone, else None."""
    path = documents.decision_path(written.file_name)
    data = read_confined(boundary.root, path)
    if data is None:
        return None
    read = decision_from_text(written.file_name, decoded_text(path, data))
    same = (read.slug, as_json(read.front), read.body) == (written.slug, as_json(written.front), written.body)
    gone = path == old_path or read_confined(boundary.root, old_path) is None
    return read if same and gone else None


def _finding(refusal: RecordError | FlowFileError | RecordTooLargeError) -> tuple[Finding, ...]:
    return (refusal.finding(),) if isinstance(refusal, FlowFileError) else tuple(refusal.findings())


def _is_other_decision(path: str, decision_path: str) -> bool:
    """Whether `path` is a decision file of the project with another id than the decision file `decision_path`:
    one the update's own values never name."""
    folder, _, name = path.rpartition("/")
    found = DECISION_FILE.fullmatch(name)
    own = DECISION_FILE.fullmatch(PurePosixPath(decision_path).name)
    return (
        folder == documents.DECISIONS_DIR
        and found is not None
        and own is not None
        and found["id"] != own["id"]
    )


def _fixed_findings(findings: Iterable[Finding], path: str, kept: Iterable[str] = ()) -> tuple[Finding, ...]:
    """`findings` of a refused update of the decision file `path`, each with the fixed message of its code and on
    `path`, so that none quotes a value of the update or of the file, nor a file name made from one; the code and
    the field location stay, and so does the name of a work limit. A `flow.write.conflict` finding is fixed text
    that names the file that changed, so it stays as it is. A finding on one of the `kept` files, the documents whose
    links the update rewrites, or on a decision file of another id, stays on that file, since the project made its
    name, not the update: a `decision.duplicate` finding keeps its message too, which names the two files that
    carry one id."""
    kept = frozenset(kept) | {documents.decision_path("index.md"), documents.DECISIONS_DIR}

    def located(found: Finding) -> str | None:
        if found.path is not None and (found.path in kept or _is_other_decision(found.path, path)):
            return found.path
        return None

    return tuple(
        found
        if found.code == CONFLICT or (found.code == _DUPLICATE and located(found))
        else error(
            found.code,
            located(found) or path,
            _FIXED_MESSAGES.get(found.code, _REFUSED_UPDATE),
            pointer=found.pointer,
            line=found.line,
            column=found.column,
            subject=found.subject if found.code in _LIMIT_CODES else None,
        )
        for found in findings
    )


def _committed_unverified(updated: Decision, rewrites: Mapping[str, str]) -> UpdateOutcome:
    """The outcome of an update that was committed, when its read-back failed: the decision as written."""
    finding = error(READ_BACK, documents.decision_path(updated.file_name), _READ_BACK)
    return UpdateOutcome(updated, (finding,), tuple(rewrites))


def _verified(
    boundary: WriteBoundary, updated: Decision, old_path: str, rewrites: Mapping[str, str]
) -> UpdateOutcome:
    """The outcome of an update that was committed: the decision read back from disk, or as written, with
    `flow.decision.read_back`, when the read-back fails or finds something else."""
    try:
        read = _read_back(boundary, updated, old_path)
    except (RecordError, FlowFileError, OSError):
        return _committed_unverified(updated, rewrites)
    if read is None:
        return _committed_unverified(updated, rewrites)
    return UpdateOutcome(read, (), tuple(rewrites))


Refuse = Callable[[Decision], Finding | None]
"""A check of the decision as the update reads it under the lock: the finding that refuses the update, or None."""


def _update(
    boundary: WriteBoundary, session: WriteSession, update: DecisionUpdate, refuse: Refuse | None = None
) -> UpdateOutcome:
    files = session.state.files
    held = _decision_paths(files)
    paths = held.get(update.decision_id, [])
    if len(paths) != 1:
        return UpdateOutcome(None, (error(UNKNOWN_DECISION, documents.DECISIONS_DIR, _UNKNOWN),))
    old_path = paths[0]
    data = files[old_path]
    if data is None:  # an editor moved or removed the file between the listing and the read
        return UpdateOutcome(None, (error(CONFLICT, old_path, _VANISHED),))
    old_name = PurePosixPath(old_path).name
    try:
        current = decision_from_text(old_name, decoded_text(old_path, data))
        refusal = None if refuse is None else refuse(current)
        if refusal is not None:
            return UpdateOutcome(None, (refusal,))
        updated = _updated(current, update, _readable_replacements(files, held, update))
    except RecordError as failure:
        return UpdateOutcome(None, _fixed_findings(failure.findings(), old_path))
    return _commit(boundary, session, (old_path, updated), files)


def _commit(
    boundary: WriteBoundary,
    session: WriteSession,
    change: tuple[str, Decision],
    files: Mapping[str, bytes | None],
) -> UpdateOutcome:
    """Commit `updated`, the replacement of the decision file `old_path`, with the rewrites of the links to it."""
    old_path, updated = change
    new_path = documents.decision_path(updated.file_name)
    rewrites = _rewrites(files, old_path, new_path) if new_path != old_path else {}
    root = root_path(boundary.root)
    # a named replacement enters the snapshot apart from the walk that leaves links out: it is read, not rewritten
    rewrites = {path: text for path, text in rewrites.items() if not (root / path).is_symlink()}
    outcome = session.commit_update(old_path, updated, rewrites)
    if outcome.committed:  # written, its commit sync failed: the decision as written, and the finding
        return UpdateOutcome(updated, _fixed_findings(outcome.findings, new_path), tuple(rewrites))
    if not outcome.written:
        return UpdateOutcome(None, _fixed_findings(outcome.findings, old_path, rewrites))
    return _verified(boundary, updated, old_path, rewrites)


def _renames(paths: list[str], update: DecisionUpdate) -> bool:
    """Whether `update` gives the one decision file `paths` a new slug, judged from its file name alone."""
    match = DECISION_FILE.fullmatch(PurePosixPath(paths[0]).name) if len(paths) == 1 else None
    if match is None:
        return False
    try:
        return _new_slug(match["slug"], update) != match["slug"]
    except RecordError:  # the update reads the same refusal again, and gives it
        return False


def _stands_at(at: ProjectAnchor, path: str) -> bool:
    """Whether anything, a file, a folder or a link, stands at the project path `path`; it is not followed."""
    try:
        (root_path(at) / path).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as failure:
        raise unreadable(path, failure) from None
    return True


def _refuse_taken_name(at: ProjectAnchor, held: Mapping[str, list[str]], update: DecisionUpdate) -> None:
    """Raise `RecordTargetExistsError` when `update` names a new file name for the decision and something other
    than the decision's own file stands there, judged by its name alone, before anything reads it: a folder, a
    file past the byte cap or a readable file with the decision's id all refuse the update the same way."""
    if update.title is None and update.slug is None:
        return
    try:
        new_name = f"{update.decision_id}-{_new_slug('', update)}.md"
    except RecordError:  # the update reads the same refusal again, and gives it
        return
    new_path = documents.decision_path(new_name)
    own = held.get(update.decision_id, [])
    if DECISION_FILE.fullmatch(new_name) is not None and own != [new_path] and _stands_at(at, new_path):
        raise RecordTargetExistsError(new_path)


def _listing(update: DecisionUpdate) -> Callable[[ProjectAnchor], list[str]]:
    """The files `update` reads: the decision and each replacement it names, and, only when the slug changes,
    every `.md` and `.yaml` file of `design/`, whose links are rewritten. A name for the decision's file that
    something else already holds is refused here, before any file is read."""

    def listing(at: ProjectAnchor) -> list[str]:
        try:
            held = _decision_paths(dict.fromkeys(decision_files(at)))
        except OSError as failure:
            raise unreadable(documents.DECISIONS_DIR, failure) from None
        _refuse_taken_name(at, held, update)
        named = dict.fromkeys((update.decision_id, *(update.superseded_by or ())))
        paths = [path for key in named for path in held.get(key, [])]
        if _renames(held.get(update.decision_id, []), update):
            paths.extend(_linked_files(at))
        return list(dict.fromkeys(paths))

    return listing


def _budgeted_reader() -> FileReader:
    """A read of one file, `read_confined`, that refuses the file which takes the call's reads past
    `MAX_LINKED_BYTES` in all."""
    total = 0

    def read(at: ProjectAnchor, path: str) -> bytes | None:
        nonlocal total
        data = read_confined(at, path)
        total += len(data or b"")
        if total > MAX_LINKED_BYTES.value:
            raise RecordTooLargeError(documents.DESIGN, MAX_LINKED_BYTES)
        return data

    return read


def _own_field_refusal(update: DecisionUpdate) -> UpdateOutcome | None:
    """The `record.schema` refusal of a rewrite whose `fields` name a key that has its own update field, on the
    decisions folder and at that key, given before anything is listed or read; None when there is none."""
    own = sorted(_OWN_FIELDS.intersection(update.fields or {}))
    if not own:
        return None
    findings = tuple(
        error("record.schema", documents.DECISIONS_DIR, _FIXED_MESSAGES["record.schema"], pointer=f"/{key}")
        for key in own
    )
    return UpdateOutcome(None, findings)


def update_decision(
    boundary: WriteBoundary, update: DecisionUpdate, *, refuse: Refuse | None = None
) -> UpdateOutcome:
    """Change one decision as `update` says, through `boundary`: a retitle, a status change, a slug rename, a
    rewrite of its body and front-matter fields, or any of them at once, in one write session and one record
    transaction under the project lock. A slug that
    changes renames the file and rewrites the links to it in the project's `design/` documents (`rewrite_links`),
    in that same transaction. The decision keeps its id. The result is the decision read back from disk.

    The call is refused, and nothing is written, for an id no file holds (`flow.decision.unknown`), a decision
    that doesn't read, a change the decision contract or its file name rule refuses, a `superseded` status
    with no replacing decision a readable file holds, a file that changed or vanished after the call read it
    (`flow.write.conflict`), a record write that fails, and the files the rename reads past `MAX_LINKED_FILES` or
    `MAX_LINKED_BYTES`. An update that was committed but could not be read back says so (`UpdateOutcome`).
    A refusal's findings carry the code and the field location, and a fixed message, never a value. A rewrite
    whose `fields` name a key with its own update field is refused first, before any file is listed or read.

    `refuse` checks the decision as the update reads it, under the lock and through the bounded reader, once it
    reads: a finding from it refuses the update with that finding as it stands, and nothing is written."""
    refused = _own_field_refusal(update)
    if refused is not None:
        return refused
    try:
        with boundary.write(_listing(update), read=_budgeted_reader()) as session:
            return _update(boundary, session, update, refuse)
    except JournalRefusedError as refusal:
        return UpdateOutcome(None, _finding(refusal))
    except SnapshotReadError as failure:
        if not isinstance(failure.failure, (FlowFileError, RecordTooLargeError)):
            raise
        return UpdateOutcome(None, _finding(failure.failure))
    except RecordTargetExistsError as taken:
        return UpdateOutcome(None, (error(CONFLICT, taken.path, _TAKEN_NAME),))
    except (FlowFileError, RecordError) as failure:
        return UpdateOutcome(None, _finding(failure))
