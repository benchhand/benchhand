# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped check lists that ``project.open(init=true)`` writes as a new project's ``flow.toml`` (design-v8.7
§2, Checks per milestone; §22, "``cad.document`` is in ``flow.toml``'s shipped ``[build]`` list"; bead bhn-uapln).

The lists are ``flow/data/lists.toml``, byte for byte: the ``[save]``, ``[build]`` and ``[release]`` lists of §2,
with ``outputs_present`` in ``[release]``. The check registry expects each check that applies whatever a list says
(C-01), so these lists only keep a new project's applicable checks from reading ``check.excluded``. The flow's
stages and transitions stay the shipped flow's, as for any ``flow.toml`` without ``[[stages]]`` (§5)."""

from __future__ import annotations

import functools
from importlib.resources import files

__all__ = ["SHIPPED_LISTS_FILE", "shipped_lists"]

SHIPPED_LISTS_FILE = "lists.toml"


@functools.cache
def shipped_lists() -> bytes:
    """The bytes of the shipped check lists, ``flow/data/lists.toml``."""
    return files("benchhand_core.flow").joinpath("data", SHIPPED_LISTS_FILE).read_bytes()
