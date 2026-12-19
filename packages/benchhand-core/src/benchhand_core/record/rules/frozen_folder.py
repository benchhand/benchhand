# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The frozen version's sealed folder, hashed once for a `validate()` call.

The acceptance anchor (`evidence_anchor.py`) and the downgrade warning (`service_downgrade.py`) both read the version
the freeze names. Each used to re-hash the whole folder against its manifest. `FrozenFolder` does it on the first
ask, whoever asks, and hands the same checked folder (`SealedFolder`) to the other rule, and a refusal too.

The reader is imported when the folder is first asked for, not with this module: the reader imports the migrate
package, whose service imports validate, which imports the rules.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from benchhand_core.record.evidence.reader import SealedFolder

__all__ = ["FrozenFolder"]


class FrozenFolder:
    """Built version `version` of the project at `root`, read and hashed on the first `get()`."""

    def __init__(self, root: Path, version: str, *, legacy_record: bool) -> None:
        self._root = root
        self._version = version
        self._legacy_record = legacy_record
        self._folder: SealedFolder | None = None
        self._refusal: Exception | None = None

    def get(self) -> SealedFolder:
        """The checked folder. BuiltVersionError (or a subclass) when the version is not built, is refused or
        doesn't match its manifest, as `read_sealed_folder`; OSError, ValueError or RecursionError when it doesn't
        read. A failure is the same one on every ask."""
        from benchhand_core.record.evidence.reader import BuiltVersionError, read_sealed_folder

        if self._refusal is not None:
            raise self._refusal
        if self._folder is None:
            try:
                self._folder = read_sealed_folder(
                    self._root, self._version, legacy_record=self._legacy_record
                )
            except (BuiltVersionError, OSError, ValueError, RecursionError) as refusal:
                self._refusal = refusal
                raise
        return self._folder
