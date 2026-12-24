# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the paths of a ``solver/mesh`` request name on disk, so that a request never writes over its input or over
the mesh it describes (design-v8.7 §6 Static analysis; M3.15).

Two spellings can name one file: through a link of a folder, as a hard link, or, on a volume that compares names
without case such as macOS's default APFS, as ``BEAM.step`` and ``beam.step``. So paths are compared by what the
file system says they name, never by their spelling:

- an existing entry by its device and inode (``os.lstat``), and by those of the file it links to (``os.stat``);
- a name that doesn't exist yet by the device and inode of the nearest existing folder on its way, with the rest of
  its parts compared as that folder's volume compares names. That is probed once per folder, by creating one empty
  file in it and asking for it again with its name in capitals and with its accents decomposed; a folder that can't
  be probed is taken to compare names without case or accent form, so a doubt refuses rather than writes.

Two existing spellings of one entry both exist, so a name that doesn't exist yet can't be an alias of one that does.
"""

from __future__ import annotations

import os
import stat
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

type Key = tuple[object, ...]
"""What a path names: ``("file", device, inode)`` for an existing one, and ``("new", device, inode, parts)`` for a
name not there yet, under the nearest existing folder."""
type Fold = Callable[[str], str]
"""How a volume compares a name: the form of the name it treats as the same."""
PROBE_PREFIX = ".solver-mesh-names-"
PROBE_SUFFIX = "-a\u00e9"
"""The probe's name ends in a small letter and an accented one, written composed (NFC)."""


def _composed(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def _caseless(name: str) -> str:
    return _composed(_composed(name).casefold())


def _same(name: str) -> str:
    return name


def probe(folder: str) -> Fold:
    """How the volume of ``folder`` compares names: an empty file is created in it, asked for again in capitals and
    with its accent decomposed (NFD), and removed."""
    try:
        handle, path = tempfile.mkstemp(prefix=PROBE_PREFIX, suffix=PROBE_SUFFIX, dir=folder)
    except (OSError, UnicodeError):
        return _caseless
    os.close(handle)
    try:
        head, name = os.path.split(path)
        caseless = os.path.lexists(os.path.join(head, name.upper()))
        composing = os.path.lexists(os.path.join(head, unicodedata.normalize("NFD", name)))
    finally:
        os.unlink(path)
    if caseless:
        return _caseless
    return _composed if composing else _same


class Folders:
    """How each folder compares names, probed once a folder."""

    def __init__(self, prober: Callable[[str], Fold] = probe) -> None:
        self._prober = prober
        self._folds: dict[Key, Fold] = {}

    def fold(self, folder: str, key: Key) -> Fold:
        if key not in self._folds:
            self._folds[key] = self._prober(folder)
        return self._folds[key]


def _key(status: os.stat_result) -> Key:
    return ("file", status.st_dev, status.st_ino)


def entry(path: str) -> frozenset[Key]:
    """What an existing ``path`` names: its own entry and the file it links to. Empty when nothing is there."""
    found: set[Key] = set()
    for look in (os.lstat, os.stat):
        try:
            found.add(_key(look(path)))
        except (OSError, ValueError):
            continue
    return frozenset(found)


@dataclass(frozen=True)
class Place:
    """What a destination names: ``entry`` what a write to it replaces, ``within`` each folder on the way from the
    request's ``outDir``, and ``under_file`` whether one of those exists and isn't a folder."""

    entry: frozenset[Key]
    within: frozenset[Key]
    under_file: bool


@dataclass
class _Walk:
    """The walk down a destination's parts: the nearest existing folder, and the parts after it."""

    path: str
    key: Key
    new: list[str]
    folders: Folders

    def new_key(self, part: str) -> Key:
        """The key of ``part``, the next part after the nearest existing folder, as that folder compares names."""
        self.new.append(part)
        fold = self.folders.fold(self.path, self.key)
        return ("new", *self.key[1:], tuple(fold(name) for name in self.new))

    def folder_key(self, part: str) -> tuple[Key, bool]:
        """The key of the folder ``part`` on the way to the destination, and whether it exists and isn't a folder."""
        path = os.path.join(self.path, part)
        status = None
        if not self.new:
            try:
                status = os.stat(path)
            except (OSError, ValueError):
                status = None
        if status is None:
            return self.new_key(part), False
        if not stat.S_ISDIR(status.st_mode):
            return _key(status), True
        self.path, self.key = path, _key(status)
        return self.key, False


def place(out_dir: str, name: str, folders: Folders) -> Place:
    """What ``outDir/<name>`` names, ``name`` a plain path of ``/``-separated parts. ``OSError`` when ``outDir``
    can't be looked up."""
    walk = _Walk(out_dir, _key(os.stat(out_dir)), [], folders)
    within = {walk.key}
    *folder_parts, leaf = name.split("/")
    for part in folder_parts:
        key, is_file = walk.folder_key(part)
        within.add(key)
        if is_file:
            return Place(frozenset(), frozenset(within), True)
    existing = frozenset() if walk.new else entry(os.path.join(walk.path, leaf))
    return Place(existing or frozenset({walk.new_key(leaf)}), frozenset(within), False)
