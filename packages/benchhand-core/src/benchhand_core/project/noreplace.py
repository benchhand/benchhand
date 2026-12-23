# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A rename that never replaces its target, for a one-path write's install and a slot's put-back (design-v8.7 §5,
One-path writes; bead bhn-gp6tx.3) [FI-1].

:func:`rename_new` is the platform's atomic no-replace rename, ``renameat2(RENAME_NOREPLACE)`` on Linux and
``renameatx_np(RENAME_EXCL)`` on macOS, called through ctypes on folder handles. Nothing checks the target first, so
nothing an editor or a checkout makes at the target in between is replaced. On a system or file system without
either call it moves nothing and says so, and the caller takes its own fallback. ``storage.bundles`` has the same
binding for the prototype's bundles; that module goes in M5.7, so this one doesn't import it."""

from __future__ import annotations

import ctypes
import errno
import functools
import os
import sys
from collections.abc import Callable
from pathlib import Path

__all__ = ["rename_new"]

_RENAME_NOREPLACE = 1  # linux/fs.h
_RENAME_EXCL = 0x00000004  # macOS sys/stdio.h
# what a call that exists gives when the file system can't honour its flag
_UNSUPPORTED = frozenset({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC

_Rename = Callable[[int, bytes, int, bytes], int]


@functools.cache
def _load() -> _Rename | None:
    """The platform's no-replace rename, bound to its flag, or None where libc has neither call."""
    libc = ctypes.CDLL(None, use_errno=True)
    name, flag = (
        ("renameatx_np", _RENAME_EXCL) if sys.platform == "darwin" else ("renameat2", _RENAME_NOREPLACE)
    )
    function = getattr(libc, name, None)
    if function is None:
        return None
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int

    def rename(source_fd: int, source: bytes, target_fd: int, target: bytes) -> int:
        return int(function(source_fd, source, target_fd, target, flag))

    return rename


def rename_new(source: Path, target: Path) -> bool:
    """Rename ``source`` to ``target`` in one step, never over anything at ``target``. True once renamed; False
    when this system or file system has no no-replace rename, and nothing moved. Anything at ``target``, a file or a
    folder, empty or not, gives ``FileExistsError`` and stays; any other failure, ``EXDEV`` included, gives
    ``OSError`` with its errno."""
    rename = _load()
    if rename is None:
        return False
    source_fd = os.open(source.parent, _FOLDER)
    try:
        target_fd = os.open(target.parent, _FOLDER)
        try:
            done = rename(source_fd, os.fsencode(source.name), target_fd, os.fsencode(target.name)) == 0
            failure = 0 if done else ctypes.get_errno()
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)
    if done:
        return True
    if failure in _UNSUPPORTED:
        return False
    if failure == errno.EEXIST:
        raise FileExistsError(failure, os.strerror(failure), os.fsdecode(target))
    raise OSError(failure, os.strerror(failure), os.fsdecode(source))
