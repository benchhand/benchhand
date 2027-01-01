# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``$id`` of a packaged schema, built from the prefix the generator read from the contracts it compiled.

A runtime consumer names a schema by its path below ``schemas/`` and never spells the prefix: the packaged
schemas, the registry ``validation`` keys by their ``$id`` and this prefix are generated together, so they move
together (ADR-0017)."""

from __future__ import annotations

from .models._id_prefix import ID_PREFIX

__all__ = ["ID_PREFIX", "contract_id"]


def contract_id(path: str) -> str:
    """The ``$id`` of the packaged schema at ``path`` below ``schemas/``, with a fragment if ``path`` has one:
    ``contract_id("store/receipt.schema.json")``."""
    return f"{ID_PREFIX}{path}"
