# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Committing and rolling back a record transaction, and recovery: the next store open settles what an earlier one left."""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import json
import os
import secrets
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_core.record.errors import RecordError, RecordTooLargeError, RecordTransactionError
from benchhand_core.record.finding import Finding, info
from benchhand_core.record.store.bounds import MAX_DOCUMENT_BYTES
from benchhand_core.record.store.containment import _at, _destination, _is_plain_path, _target
from benchhand_core.record.store.effects import _NOT_REGULAR, _path_refused, _read_failure, _write_failure
from benchhand_core.record.store.view import _read_generation, _transaction_folder
from benchhand_core.record.store.vocabulary import (
    _DISCARD_PREFIX,
    _GENERATION_NAME,
    _GENERATION_TEXT,
    _JOURNAL_FORMAT,
    _JOURNAL_FORMAT_1,
    _JOURNAL_NAME,
    _LENGTH_DIFFERS,
    _MANIFEST_NAME,
    _SHA256_HEX,
    _STAGING_PREFIX,
    _UNMATCHED,
    COMMIT_UNCONFIRMED,
    MAX_JOURNAL_BYTES,
    RECOVERY_CONFLICT,
    TRANSACTION_RECOVERED,
    TRANSACTION_TOO_LARGE,
    TRANSACTION_UNRECOVERABLE,
    TXN_FOLDER,
    TXN_GENERATION,
    TXN_JOURNAL,
    Journalled,
    ManifestEntry,
    RecordChangedError,
    RecordTargetExistsError,
)
from benchhand_core.storage.atomic import make_dirs, sync_folder, write_atomic, write_new
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError, read_regular
from benchhand_core.storage.lock import ProjectLock


def settle_journal(project: Path, lock: ProjectLock) -> list[Finding]:
    """For spec 001's write boundary, which holds the project lock `lock`: settle what an interrupted record
    transaction left before the boundary reads its snapshot, as a transaction's start does, and give
    `record.transaction_recovered` when it restored one. `project` is the project folder.

    It takes no lock of its own: the boundary's lock keeps every record writer out. A project
    without `.benchhand/record-txn/` has no journal, and nothing is created. A journal that can't be restored
    refuses with `record.transaction_unrecoverable`, and one whose targets changed since with
    `record.recovery_conflict`, which the boundary then refuses its publication with; it never proceeds as if
    there were no journal."""
    lock.check(project)
    folder = _target(project, TXN_FOLDER)
    if not os.path.lexists(folder):  # no record transaction ever ran here
        return []
    return _recover(project, folder)


def _apply(
    root: Path,
    writes: dict[str, str | None],
    created: set[str],
    expected: Mapping[str, tuple[str, bytes]] | None = None,
) -> None:
    """Write every staged file, `writes` by its resolved destination (`_destination`), as one transaction, under
    the project lock: journal every target's earlier bytes and after-state, replace each target, bump the
    generation, then commit by renaming the journal away (`_commit`). Each target of `created` is installed
    without a replace: one that is there already, or lands before its link, refuses with
    `RecordTargetExistsError`, before `.benchhand/record-txn/` is made when it is there at the snapshot. A target
    of `expected` (its record path and bytes, by destination) whose bytes at the snapshot are other ones refuses
    with `RecordChangedError`, before that folder is made. A failure before that rename rolls every target the
    transaction reached back, then raises."""
    entries = _checked_entries(root, writes, created, expected or {})
    data = _journal_data(entries)
    folder = _transaction_folder(root)
    _write_journal(folder, data)
    attempted = 0
    try:
        for path, text in writes.items():
            attempted += 1
            _install(root, path, text, created)
        _bump_generation(folder)
        discard = _rename_journal_away(folder)
    except RecordTargetExistsError:  # its link found the name taken: that target was never reached
        # Accepted gap (S13 r2): losing this race still made the journal folder and bumps the generation in
        # the roll-back; only `.benchhand/` transaction state changes, and the write is refused.
        _roll_back(root, folder, entries[: attempted - 1])
        raise
    except BaseException:
        _roll_back(root, folder, entries[:attempted])
        raise
    _commit(folder, discard)


def _checked_entries(
    root: Path, writes: dict[str, str | None], created: set[str], expected: Mapping[str, tuple[str, bytes]]
) -> list[Journalled]:
    """The journal entry of every target of ``writes``, once none of ``created`` is taken and none of ``expected``
    has other bytes than expected at the snapshot. Else the refusal."""
    # A new file's name is checked before any target is read, without following a link there, so a link at
    # that name refuses as taken even when reading through it would fail (S13 final delta).
    taken = [path for path in writes if path in created and os.path.lexists(_at(root, path))]
    if taken:
        raise RecordTargetExistsError(taken[0])
    entries = [_journal_entry(root, path, text) for path, text in writes.items()]
    taken = [entry.path for entry in entries if entry.path in created and entry.earlier is not None]
    if taken:
        raise RecordTargetExistsError(taken[0])
    changed = [named for entry in entries if (named := _changed(entry, expected)) is not None]
    if changed:
        raise RecordChangedError(changed[0])
    return entries


def _install(root: Path, path: str, text: str | None, created: set[str]) -> None:
    """Install one target: a new file without a replace, else replace it or remove it."""
    if path in created and text is not None:
        _create_target(root, path, text)
    else:
        _write_target(root, path, text)


def _changed(entry: Journalled, expected: Mapping[str, tuple[str, bytes]]) -> str | None:
    """The record path of `entry`'s target when its bytes at the snapshot aren't the expected ones, else None."""
    if entry.path not in expected:
        return None
    path, data = expected[entry.path]
    return None if entry.earlier == data else path


def _journal_entry(root: Path, path: str, text: str | None) -> Journalled:
    """The journal entry of the target at the resolved destination `path`: its earlier bytes and the sha256 of
    `text`, its after-state, which is absent for a removal (`text` None)."""
    after = None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Journalled(path, resolved=True, earlier=_earlier(root, path), after_sha256=after)


def _earlier(root: Path, path: str) -> bytes | None:
    """The bytes of the target at the resolved destination `path` (`_destination`) before the transaction, None
    when it is absent. It is read by `read_regular`; one that isn't a regular file is refused with
    `record.path_refused` (FR-080)."""
    try:
        return read_regular(_at(root, path), MAX_DOCUMENT_BYTES.value)
    except FileNotFoundError:
        return None
    except FileOverCapError:
        raise RecordTooLargeError(path, MAX_DOCUMENT_BYTES) from None
    except NotRegularFileError:
        raise _path_refused(path, _NOT_REGULAR) from None
    except OSError as failure:
        raise RecordError(path, _read_failure(failure)) from None


def _write_target(root: Path, path: str, text: str | None) -> None:
    """Replace the target at the resolved destination `path` (`_destination`) whole by `write_atomic`, which syncs
    its folder; a folder it makes is synced into its parent (`make_dirs`). A removal (`text` None) unlinks it, if
    it is there, and syncs its folder."""
    target = _at(root, path)
    try:
        if text is None:
            _remove(target)
            return
        make_dirs(target.parent)
        write_atomic(target, text.encode("utf-8"))
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _create_target(root: Path, path: str, text: str) -> None:
    """Create the target at the resolved destination `path` (`_destination`) by `write_new`, which never replaces
    a file and syncs its folder; a name already taken refuses with `RecordTargetExistsError`, nothing written."""
    target = _at(root, path)
    try:
        make_dirs(target.parent)
        try:
            write_new(target, text.encode("utf-8"))
        except FileExistsError:
            raise RecordTargetExistsError(path) from None
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _journal_data(entries: list[Journalled]) -> bytes:
    """The journal of `entries` as `.benchhand/record-txn/journal` holds it. One past `MAX_JOURNAL_BYTES` refuses
    with `record.transaction_too_large`, before anything is made or touched."""
    listed = [
        {
            "destination": entry.path,
            "size": None if entry.earlier is None else len(entry.earlier),
            "earlier": None if entry.earlier is None else base64.b64encode(entry.earlier).decode("ascii"),
            "after_sha256": entry.after_sha256,
        }
        for entry in entries
    ]
    data = json.dumps({"format": _JOURNAL_FORMAT, "entries": listed}).encode("utf-8")
    if len(data) > MAX_JOURNAL_BYTES:
        message = (
            f"the save's journal would be {len(data):,} bytes, past the fixed cap of {MAX_JOURNAL_BYTES:,} bytes "
            "a recovery reads, so nothing is written; save fewer or smaller files at a time"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=TRANSACTION_TOO_LARGE)
    return data


def _write_journal(folder: Path, data: bytes) -> None:
    """Write the journal `data` (`_journal_data`) to `.benchhand/record-txn/journal` in one step, by
    `write_atomic`. A failure leaves no journal, and no target is touched. One published before its folder sync
    failed is retired, as far as it can be."""
    try:
        write_atomic(folder / _JOURNAL_NAME, data)
    except OSError as failure:
        if os.path.lexists(folder / _JOURNAL_NAME):  # renamed into place, then the folder sync failed
            with contextlib.suppress(RecordError):
                _retire(folder)
        raise RecordError(TXN_JOURNAL, _write_failure(failure)) from None


def _bump_generation(folder: Path) -> None:
    """Add one to `.benchhand/record-txn/generation`, replaced whole; an unreadable counter refuses the write."""
    try:
        data = _read_generation(folder)
        if data is not None and _GENERATION_TEXT.fullmatch(data) is None:
            message = "the generation can't be read, so writes are refused until it is repaired by hand"
            raise RecordTransactionError(TXN_GENERATION, message, code=TRANSACTION_UNRECOVERABLE)
        number = 0 if data is None else int(data)
        write_atomic(folder / _GENERATION_NAME, f"{number + 1}\n".encode())
    except OSError as failure:
        raise RecordError(TXN_GENERATION, _write_failure(failure)) from None


def _rename_journal_away(folder: Path) -> str:
    """Rename the journal to a `.discard-<hex>` name in `folder`, and give that name: the step that retires it."""
    discard = f"{_DISCARD_PREFIX}{secrets.token_hex(8)}"
    try:
        os.rename(folder / _JOURNAL_NAME, folder / discard)
    except OSError as failure:
        raise RecordError(TXN_JOURNAL, _write_failure(failure)) from None
    return discard


def _commit(folder: Path, discard: str) -> None:
    """The commit point, once the journal is renamed to `discard`: sync `folder`, then remove the discard. A sync
    that fails leaves every target written but the commit not known to be on disk: `record.commit_unconfirmed`,
    which is not a rollback."""
    try:
        sync_folder(folder)
    except OSError:
        _remove_flat_folder(folder / discard)
        message = (
            f"the save is in place, but the sync of {TXN_FOLDER} after its journal was retired failed, so it is "
            "not known to be on disk; check the record, and save again if it isn't as you wrote it"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=COMMIT_UNCONFIRMED) from None
    _remove_flat_folder(folder / discard)


def _retire(folder: Path) -> None:
    """Retire the journal once every target is as it was: bump the generation, rename the journal away and sync
    `folder`, then remove the discard. A sync that fails after the rename leaves the discard in place, since a `/1`
    discard is a folder emptied one file at a time, and the next open syncs before it removes it
    (`_clear_leftovers`). The targets already hold their earlier bytes, so a journal that comes back finds nothing
    to restore."""
    _bump_generation(folder)
    discard = _rename_journal_away(folder)
    try:
        sync_folder(folder)
    except OSError:
        return
    _remove_flat_folder(folder / discard)


def _roll_back(root: Path, folder: Path, entries: list[Journalled]) -> None:
    """Restore every earlier byte of the targets the transaction reached, `entries`, and remove every file it
    created, then retire the journal; when that fails, the journal stays and `record.transaction_unrecoverable`
    refuses writes until a store open restores it. A target edited meanwhile stops it with
    `record.recovery_conflict` (`_restore`)."""
    _restore_all(root, entries, checked=True)
    try:
        _retire(folder)
    except RecordError as refusal:
        raise _unrecoverable("the rolled-back journal can't be deleted", refusal) from None


def _restore_all(root: Path, entries: list[Journalled], *, checked: bool) -> None:
    for entry in entries:
        try:
            _restore(root, entry, checked=checked)
        except RecordTransactionError:
            raise
        except RecordError as refusal:
            raise _unrecoverable("a file of the journal can't be restored", refusal) from None
        except OSError as failure:
            cause = RecordError(entry.path, _write_failure(failure))
            raise _unrecoverable("a file of the journal can't be restored", cause) from None


def _restore(root: Path, entry: Journalled, *, checked: bool) -> None:
    """Put the target of `entry`, at its resolved destination (`_destination`), back as it was: its earlier bytes,
    replaced whole unless it holds them already, or, for a target that was absent, no file. Its folder is synced
    even when it was as it was already, since a recovery killed before that sync may have left the change in
    memory only. When `checked`, as for an entry with an after-state, the bytes read just before the replace or
    the removal must be its earlier bytes or its after-state, or it stops with `record.recovery_conflict`: an
    edit made since the all-target check (`_refuse_conflicts`) is never overwritten."""
    target = _at(root, entry.path)
    if not checked and entry.earlier is None:  # a /1 entry for a created file: remove it, no read needed
        _remove(target)
        return
    now = _current(target)
    if now == entry.earlier:
        with contextlib.suppress(FileNotFoundError):  # no folder left, so no entry to sync
            sync_folder(target.parent)
        return
    if checked and not _is_journalled_state(entry, now):
        raise _recovery_conflict([entry.path])
    if entry.earlier is None:
        _remove(target)
    else:
        make_dirs(target.parent)
        write_atomic(target, entry.earlier)


def _remove(target: Path) -> None:
    """Unlink `target` if it is there, then sync its folder if that is there."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(target)
    with contextlib.suppress(FileNotFoundError):
        sync_folder(target.parent)


def _current(target: Path) -> object:
    """The bytes of the file `target` now: None when it is absent, and `_UNMATCHED` when it is past the text cap
    or not a regular file, which matches no state a journal records."""
    try:
        return read_regular(target, MAX_DOCUMENT_BYTES.value)
    except FileNotFoundError:
        return None
    except (FileOverCapError, NotRegularFileError):
        return _UNMATCHED


def _unrecoverable(message: str, cause: RecordError | None = None) -> RecordTransactionError:
    shown = f"{message}, so writes are refused until the journal is restored or removed by hand"
    return RecordTransactionError(TXN_JOURNAL, shown, code=TRANSACTION_UNRECOVERABLE, cause=cause)


def _remove_flat_folder(folder: Path) -> None:
    """Remove the scratch entry `folder`: a real folder and the files in it, as a `/1` journal holds only files;
    a link or a file at that name is unlinked itself, never followed, so a removal never reaches outside
    `record-txn/`. One that can't be removed stays, and the next writer tries again."""
    try:
        if not stat.S_ISDIR(os.lstat(folder).st_mode):
            os.unlink(folder)
            return
        for entry in os.listdir(folder):
            os.unlink(folder / entry)
        os.rmdir(folder)
    except OSError:
        return


def _recover(root: Path, folder: Path) -> list[Finding]:
    """Under the project lock, before a writer's own work: clear what an interrupted journal write or retirement
    left, then restore a journal's earlier bytes and report it. A `/2` journal is restored only when every target
    holds its earlier bytes or its after-state (`_refuse_conflicts`); a `/1` journal records no after-state and is
    restored as it is. A journal that can't be read or restored is never treated as absent: it refuses with
    `record.transaction_unrecoverable`."""
    try:
        _clear_leftovers(folder)
        if not os.path.lexists(folder / _JOURNAL_NAME):
            return []
        entries, with_after_states = _read_journal(folder)
    except OSError as failure:
        raise _unrecoverable(f"the journal {_read_failure(failure)}") from None
    restorable = _resolved_entries(root, entries)
    if with_after_states:
        _refuse_conflicts(root, restorable)
    _restore_all(root, restorable, checked=with_after_states)
    try:
        _retire(folder)
    except RecordError as refusal:
        raise _unrecoverable("the restored journal can't be deleted", refusal) from None
    message = (
        f"an interrupted record transaction was rolled back: {len(entries)} files are as they were before it"
    )
    return [info(TRANSACTION_RECOVERED, TXN_JOURNAL, message)]


def _resolved_entries(root: Path, entries: list[Journalled]) -> list[Journalled]:
    """The journal's `entries` by their resolved destinations (`_destination`). One that holds its resolved
    destination is resolved once more, and one that resolves to another file now, as through a link placed since,
    can't be restored, so a recovery never writes or removes a file the transaction didn't. One of an early `/1`
    build, which holds its record path, resolves as it did when it was written. One that resolves outside the
    project folder or into `.benchhand/` can't be restored. A refusal comes before any restore."""
    restorable: list[Journalled] = []
    try:
        for entry in entries:
            destination = _destination(root, entry.path)
            if entry.resolved and destination != entry.path:
                raise _path_refused(entry.path, "resolves to another file than the one journalled")
            restorable.append(dataclasses.replace(entry, path=destination))
    except RecordError as refusal:
        raise _unrecoverable("a file of the journal can't be restored", refusal) from None
    return restorable


def _refuse_conflicts(root: Path, entries: list[Journalled]) -> None:
    """Refuse with `record.recovery_conflict`, before anything is restored, when a target of `entries` holds
    neither its earlier bytes nor its after-state, absent counting as a state: it was edited since the
    transaction was interrupted, and a restore would overwrite that edit."""
    conflicted = [entry.path for entry in entries if not _holds_a_journalled_state(root, entry)]
    if conflicted:
        raise _recovery_conflict(conflicted)


def _recovery_conflict(conflicted: list[str]) -> RecordTransactionError:
    message = (
        f"{', '.join(conflicted)} changed since an interrupted record transaction, so it is not rolled back "
        f"and writes are refused; keep or revert each edit by hand, then delete {TXN_JOURNAL}"
    )
    return RecordTransactionError(TXN_JOURNAL, message, code=RECOVERY_CONFLICT)


def _holds_a_journalled_state(root: Path, entry: Journalled) -> bool:
    try:
        now = _current(_at(root, entry.path))
    except OSError as failure:
        cause = RecordError(entry.path, _read_failure(failure))
        raise _unrecoverable("a file of the journal can't be read", cause) from None
    return _is_journalled_state(entry, now)


def _is_journalled_state(entry: Journalled, now: object) -> bool:
    """Whether `now`, a target's bytes as `_current` gives them, is the earlier state of `entry` or its
    after-state, absent counting as a state."""
    if now == entry.earlier:
        return True
    if now is None:
        return entry.after_sha256 is None
    return isinstance(now, bytes) and hashlib.sha256(now).hexdigest() == entry.after_sha256


def _clear_leftovers(folder: Path) -> None:
    """Remove what an interrupted journal write or retirement left in `record-txn/`: a journal's temporary file
    (`write_atomic`), a `/1` staging folder, or a journal renamed away. `folder` is synced first, so the rename
    that retired a discard is on disk before the discard is emptied; a sync that fails leaves them all, and the
    next open tries again."""
    leftovers = [name for name in os.listdir(folder) if name.startswith((_STAGING_PREFIX, _DISCARD_PREFIX))]
    if not leftovers:
        return
    try:
        sync_folder(folder)
    except OSError:
        return
    for name in leftovers:
        _remove_flat_folder(folder / name)


def _read_journal(folder: Path) -> tuple[list[Journalled], bool]:
    """The journal's entries, and whether they record after-states: a `/2` journal is a file, and a `/1` journal,
    of the previous release, a folder (`_read_journal_1`). Any fault refuses."""
    journal = folder / _JOURNAL_NAME
    if journal.is_dir():
        return _read_journal_1(journal), False
    try:
        data = read_regular(journal, MAX_JOURNAL_BYTES)
    except FileOverCapError:
        raise _unrecoverable("the journal is past its fixed read cap") from None
    except NotRegularFileError:
        raise _unrecoverable("the journal is not a regular file") from None
    entries = [_entry_2(entry) for entry in _journal_listing(data, _JOURNAL_FORMAT)]
    _refuse_duplicates(entries)
    return entries, True


def _journal_listing(data: bytes | None, known: str) -> list[Any]:
    """The entries of the journal document `data` in format `known`; one that doesn't parse refuses."""
    try:
        document = json.loads(b"" if data is None else data)
    except (UnicodeDecodeError, ValueError):
        raise _unrecoverable("the journal can't be read") from None
    listed = (
        document.get("entries") if isinstance(document, dict) and document.get("format") == known else None
    )
    if not isinstance(listed, list):
        raise _unrecoverable("the journal is not one this release reads")
    return listed


def _refuse_duplicates(entries: list[Journalled]) -> None:
    if len({entry.path for entry in entries}) != len(entries):
        raise _unrecoverable("the journal names a file twice")


def _entry_2(entry: Any) -> Journalled:
    """A `/2` journal entry: its destination, the base64 of its earlier bytes and their size (both null for a
    target that was absent), and the sha256 of its after-state (null for one left absent)."""
    malformed = _unrecoverable("an entry of the journal is malformed")
    if not isinstance(entry, dict) or set(entry) != {"destination", "size", "earlier", "after_sha256"}:
        raise malformed
    path, size, encoded, after = entry["destination"], entry["size"], entry["earlier"], entry["after_sha256"]
    if not (isinstance(path, str) and _is_plain_path(path)):
        raise malformed
    if not (after is None or (isinstance(after, str) and _SHA256_HEX.fullmatch(after) is not None)):
        raise malformed
    return Journalled(path, resolved=True, earlier=_earlier_copy(size, encoded), after_sha256=after)


def _earlier_copy(size: Any, encoded: Any) -> bytes | None:
    """The earlier bytes of a `/2` entry, from their base64 `encoded`, checked against their recorded `size`."""
    if size is None and encoded is None:
        return None
    if not (_is_size(size) and isinstance(encoded, str)):
        raise _unrecoverable("an entry of the journal is malformed")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:  # binascii.Error, and the ValueError of text that isn't ASCII
        raise _unrecoverable("an entry of the journal is malformed") from None
    if len(data) != size:
        raise _unrecoverable(_LENGTH_DIFFERS)
    return data


def _is_size(size: Any) -> bool:
    return isinstance(size, int) and not isinstance(size, bool) and size >= 0


def _read_journal_1(journal: Path) -> list[Journalled]:
    """A `/1` journal, of the previous release: `manifest.json` lists each target with the size of its earlier
    bytes, and `<n>` holds the earlier bytes of the n-th entry, each checked against its recorded size."""
    try:
        manifest: bytes | None = read_regular(journal / _MANIFEST_NAME, MAX_JOURNAL_BYTES)
    except FileNotFoundError:
        manifest = None
    except FileOverCapError:
        raise _unrecoverable("the journal is past its fixed read cap") from None
    listed = [_entry_1(entry) for entry in _journal_listing(manifest, _JOURNAL_FORMAT_1)]
    if sum(size for _, _, size in listed if size is not None) > MAX_JOURNAL_BYTES:  # each size is at least 0
        raise _unrecoverable("the journal is past its fixed read cap")
    entries = [
        Journalled(path, resolved=resolved, earlier=_entry_bytes(journal, index, size))
        for index, (path, resolved, size) in enumerate(listed)
    ]
    _refuse_duplicates(entries)
    return entries


def _entry_1(entry: Any) -> ManifestEntry:
    """A `/1` manifest entry: its path, under `destination` (resolved) or `path` (a record path, as an early build
    wrote), with its earlier bytes' size and sha256, both null for a target that was absent. The sha256 isn't
    checked: the size is."""
    keys = set(entry) if isinstance(entry, dict) else set()
    named = keys - {"size", "sha256"}
    if len(keys) != len(named) + 2 or named not in ({"destination"}, {"path"}):
        raise _unrecoverable("an entry of the journal's manifest is malformed")
    [key] = named
    path, size = entry[key], entry["size"]
    if not (isinstance(path, str) and _is_plain_path(path)) or not (size is None or _is_size(size)):
        raise _unrecoverable("an entry of the journal's manifest is malformed")
    return path, key == "destination", size


def _entry_bytes(journal: Path, index: int, size: int | None) -> bytes | None:
    """The earlier bytes of `/1` entry `index`, read within its recorded `size`; a copy of another length refuses."""
    if size is None:
        return None
    try:
        data = read_regular(journal / str(index), size)
    except (FileNotFoundError, FileOverCapError):
        raise _unrecoverable(_LENGTH_DIFFERS) from None
    if len(data) != size:
        raise _unrecoverable(_LENGTH_DIFFERS)
    return data
