# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.machines.library import library_dir
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.op_ids import minting
from benchhand_core.tools.version_delete import version_delete_body
from benchhand_core.tools.version_store import (
    version_diff_body,
    version_list_body,
    version_restore_body,
    version_save_body,
)
from benchhand_core.tools.version_verify import version_store_verify_body
from benchhand_core.tools.wiring.shared import built_factory, placeholder

_version_verify = built_factory(version_store_verify_body)
"""``version.verify``, the verification of a saved version, its kept build and its release (design-v8.7 §5 Verify;
bead bhn-hdcaj.7). It reads the project root from each call."""


def _version_save(inputs: RunInputs) -> ToolBody:
    """The named save, ``version.save``, over the run's machine library (design-v8.7 §§5, 7; bead bhn-gp6tx.12)."""
    return built_factory(lambda: version_save_body(lambda: library_dir(inputs.environ, inputs.home)))(inputs)


_version_list = built_factory(version_list_body)
"""``version.list``, the project's saved versions (design-v8.7 §§3, 4; bead bhn-gp6tx.12)."""


def _version_diff(inputs: RunInputs) -> ToolBody:
    """``version.diff``, the entity diff of two sides, each a saved version or ``@working``, over the run's machine
    library (design-v8.7 §8; beads bhn-gp6tx.12, bhn-gp6tx.20)."""
    return built_factory(lambda: version_diff_body(lambda: library_dir(inputs.environ, inputs.home)))(inputs)


_version_restore = built_factory(version_restore_body)
"""``version.restore``, a saved version restored over a write plan (design-v8.7 §5; bead bhn-gp6tx.12)."""


def _version_delete(inputs: RunInputs) -> ToolBody:
    """``version.delete``, a saved version deleted, leaving its tombstone, on the project the session bound
    (design-v8.7 §5 Delete; bead bhn-dvcjf.3)."""
    return built_factory(lambda: version_delete_body(inputs.session))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "version.delete": _version_delete,
        "version.diff": _version_diff,
        "version.list": _version_list,
        "version.parts": placeholder(
            "version.parts"
        ),  # M5.7 slice (f2): the old layout's; slice (h) drops it
        "version.restore": minting(_version_restore),
        "version.save": minting(_version_save),
        "version.verify": _version_verify,
    }
)
