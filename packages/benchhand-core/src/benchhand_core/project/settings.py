# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's ``benchhand.toml`` as a project file (design-v8.4 §1, Formats; bead bhn-yxm1r.4).

The settings loader (:mod:`benchhand_core.config.load`) reads the file under the same cap and judges it against the
config contract. This loader stands at the project boundary over it and holds one rule of the project files that
the settings loader doesn't: benchhand never writes a project TOML file with no bytes, so a zero-byte one was
emptied and is ``record.empty``, as it is for every other kind. A file that is absent still gives the defaults."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.project.load import Loaded
from benchhand_core.project.read import empty_finding
from benchhand_core.storage.inside import PathOutsideRootError, inside

CONFIG_FILE = "benchhand.toml"


def load_project_settings(root: Path) -> Loaded[BenchhandConfig]:
    """``benchhand.toml`` below ``root`` as one :class:`Loaded`: the document is the file's own values, the model
    the config with every setting the file leaves out at its default, and ``model`` is ``None`` while any error
    stands. A warning, such as ``settings.retired_key`` for a key whose value is ignored, keeps the model and is
    among the findings. An absent file gives the defaults and no finding; a zero-byte one gives ``record.empty``."""
    return read_project_settings(root)[0]


def read_project_settings(root: Path) -> tuple[Loaded[BenchhandConfig], str | None]:
    """``benchhand.toml`` below ``root`` as :func:`load_project_settings` gives it, with the sha256 of the very
    bytes it was judged from, read once: None when no bytes were read, an absent file's or one that can't be
    read."""
    if _is_zero_bytes(root):
        return Loaded(CONFIG_FILE, None, None, (empty_finding(CONFIG_FILE),)), hashlib.sha256(b"").hexdigest()
    loaded = load_config(ConfigPaths(user_file=None, project_file=root / CONFIG_FILE))
    document = loaded.layers[0].values if loaded.layers else None
    if document is None and not loaded.findings:
        document = {}
    model = None if any(each.severity == Severity.error for each in loaded.findings) else loaded.config
    sha256 = loaded.reads[0].sha256 if loaded.reads else None
    return Loaded(CONFIG_FILE, document, model, loaded.findings), sha256


def _is_zero_bytes(root: Path) -> bool:
    """Whether ``benchhand.toml`` is a regular file inside the project folder with no bytes. Anything else, a file
    that is absent or can't be looked at included, is the settings loader's to name."""
    try:
        info = os.stat(inside(root, CONFIG_FILE))
    except (OSError, PathOutsideRootError):
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size == 0
