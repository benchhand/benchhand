# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The user state and cache folders (spec 003, FR-042): each is the folder the edge passes, else its platform
default for ``benchhand``. Naming them creates nothing, and the core reads no environment variable of its own."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import platformdirs

__all__ = ["UserFolders", "user_folders"]

_APP_NAME = "benchhand"


@dataclass(frozen=True)
class UserFolders:
    """The user state folder and the user cache folder (FR-042). Naming them creates nothing."""

    state: Path  # spec 011's `logs/audit/` of a call with no project
    cache: Path  # spec 010's provider environments and CLI output folders


def user_folders(state_dir: Path | None = None, cache_dir: Path | None = None) -> UserFolders:
    """Name the user state and cache folders: each is the folder the edge passes, else its platform default.

    The edge reads the state and cache directory variables and passes them here; the core reads no
    environment variable of its own. The two folders are independent: neither is derived from the other.
    """
    return UserFolders(
        state=platformdirs.user_state_path(_APP_NAME) if state_dir is None else state_dir,
        cache=platformdirs.user_cache_path(_APP_NAME) if cache_dir is None else cache_dir,
    )
