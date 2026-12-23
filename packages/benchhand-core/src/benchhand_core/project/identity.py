# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product's identity as a reader gives it: each of ``title``, ``maker``, ``contact`` and ``licensor`` of the
``[project]`` table known with its value, or unknown (design-v8.7 §2, Product identity [INV-5]).

A field the table doesn't hold, in a project with no ``[project]`` table or with one that omits it, is ``Unknown``.
A blank value counts as unknown, never as a known empty string. The reader never gives a placeholder such as
"UNKNOWN" or "TBD": a writer that needs words for an unknown field chooses them itself."""

from __future__ import annotations

from benchhand_contracts.models.config.benchhand_schema import ProjectSettings

from benchhand_core.record.identity import Field, Identity, Known, Unknown, of_group

__all__ = ["Field", "Identity", "Known", "Unknown", "read_identity"]


def read_identity(settings: ProjectSettings | None) -> Identity:
    """Each identity field of the ``[project]`` table ``settings``, known or unknown."""
    return of_group(settings)
